"""agent-comms-model-agent: a bus thread's end of an OpenAI-compatible chat endpoint.

Runs on the bus host. Takes one thread name on the bus (what senders @mention and DM) and one
model endpoint; every message the thread receives goes through one chat/completions call, and
the typed reply comes straight back from the thread. No Claude session in the middle.

The transport returns one ``ModelReply`` family member: ``ChatCompletion`` on success, or one of
``HttpFailure``, ``TransportFailure``, ``NonJsonReply``, ``MalformedReply`` or ``EmptyContent``.
Each member owns ``display()``, so the daemon never branches on a kind; a consumer that wants to
know what happened asks the family instead of parsing a bracketed prefix.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import ClassVar

from metaclass_registry.declared_family import DeclaredFamily

from agent_comms.comms import Comms
from agent_comms.errors import RelationViolationError
from agent_comms.execution.launch_root import LaunchRoot
from agent_comms.execution.process_platform import ProcessIdentity, ProcessName
from agent_comms.execution.provider_records import ParsedThinking
from agent_comms.installer.active_route import resolve_comms_route
from agent_comms.messaging.agent_inbox import TakenInputStart
from agent_comms.messaging.channel_targets import ChannelTarget, Tag
from agent_comms.messaging.message_reference import AfterMessageStart, InboxStart
from agent_comms.messaging.messages import InfoKind
from agent_comms.projects.checkouts import Checkout
from agent_comms.registry.threads import ExternalThread
import re


MODEL_AGENT_PROCESS = ProcessName("ac-model-agent")


class SamplingOutcome(ABC):
    """State of rejection sampling across candidate completions."""

    settled: ClassVar[bool] = False

    @abstractmethod
    def consider(self, reply: ChatCompletion, verdict: SlopVerdict) -> SamplingOutcome: ...

    @abstractmethod
    def finish(self, attempts: int) -> tuple[ModelReply, str]: ...


@dataclass(frozen=True, slots=True)
class NoCandidate(SamplingOutcome):
    def consider(self, reply: ChatCompletion, verdict: SlopVerdict) -> SamplingOutcome:
        return ScoredCandidate(reply, verdict)

    def finish(self, attempts: int) -> tuple[ModelReply, str]:
        raise RuntimeError("Rejection sampling finished without any candidate")


@dataclass(frozen=True, slots=True)
class ScoredCandidate(SamplingOutcome):
    reply: ChatCompletion
    verdict: SlopVerdict

    def consider(self, reply: ChatCompletion, verdict: SlopVerdict) -> SamplingOutcome:
        if verdict.structural_reward > self.verdict.structural_reward:
            return ScoredCandidate(reply, verdict)
        return self

    def finish(self, attempts: int) -> tuple[ModelReply, str]:
        footer = (f"\n\n> _rejection-sampled {attempts}×, best reward "
                  f"{self.verdict.structural_reward:.2f}; triggered {self.verdict.triggered}_")
        return self.reply, self.reply.display() + footer


@dataclass(frozen=True, slots=True)
class SettledCandidate(SamplingOutcome):
    settled: ClassVar[bool] = True
    reply: ModelReply
    rendered: str

    def consider(self, reply: ChatCompletion, verdict: SlopVerdict) -> SamplingOutcome:
        return self

    def finish(self, attempts: int) -> tuple[ModelReply, str]:
        return self.reply, self.rendered


class ModelReply(DeclaredFamily, affix="Reply"):
    """Everything a chat/completions call can produce: one completion, or one named failure."""

    @abstractmethod
    def display(self) -> str:
        """The text the sender sees on the bus."""

    def record_in(self, history: list[dict[str, str]]) -> None:
        """Only successful completions enter per-sender conversation history."""

    def log_summary(self, rendered: str) -> str:
        """Failure types log their reply content inline so stdout shows what failed."""
        return self.display()

    def sample(
        self,
        attempt: int,
        total: int,
        context: ResponseContext,
        current: SamplingOutcome,
    ) -> SamplingOutcome:
        """Transport/decode failures settle immediately instead of being rejection-sampled."""
        return SettledCandidate(self, self.display())


@dataclass(frozen=True, slots=True)
class ChatCompletion(ModelReply):
    content: str
    finish_reason: str
    completion_tokens: int | None
    thinking: str = ""

    def display(self) -> str:
        parts: list[str] = []
        if self.thinking:
            quoted = "\n".join(
                f"> {line}" if line else ">" for line in self.thinking.splitlines()
            )
            parts.append(f"> _Thinking:_\n{quoted}")
        if self.content:
            parts.append(self.content)
        body = "\n\n".join(parts)
        return (f"{body}\n\n---\n"
                f"_{self.completion_tokens or '?'} tokens, finish {self.finish_reason}_")

    def record_in(self, history: list[dict[str, str]]) -> None:
        if self.content:
            history.append({"role": "assistant", "content": self.content})

    def log_summary(self, rendered: str) -> str:
        return f"{len(rendered)} chars"

    def sample(
        self,
        attempt: int,
        total: int,
        context: ResponseContext,
        current: SamplingOutcome,
    ) -> SamplingOutcome:
        verdict = verify_all(self.content, context)
        print(f"[model-agent]   candidate {attempt + 1}/{total}: "
              f"reward={verdict.structural_reward:.2f} triggered={verdict.triggered}",
              flush=True)
        if verdict.passed:
            return SettledCandidate(self, self.display())
        return current.consider(self, verdict)


@dataclass(frozen=True, slots=True)
class EmptyContentReply(ModelReply):
    finish_reason: str

    def display(self) -> str:
        return f"[model-agent empty content, finish={self.finish_reason}]"


@dataclass(frozen=True, slots=True)
class HttpFailureReply(ModelReply):
    status: int
    detail: str

    def display(self) -> str:
        return f"[model-agent http {self.status}: {self.detail}]"


@dataclass(frozen=True, slots=True)
class TransportFailureReply(ModelReply):
    error_name: str
    detail: str

    def display(self) -> str:
        return f"[model-agent transport error: {self.error_name}: {self.detail}]"


@dataclass(frozen=True, slots=True)
class NonJsonReply(ModelReply):
    detail: str

    def display(self) -> str:
        return f"[model-agent non-JSON reply: {self.detail}]"


@dataclass(frozen=True, slots=True)
class MalformedReply(ModelReply):
    error_name: str

    def display(self) -> str:
        return f"[model-agent malformed reply: {self.error_name}]"


def _completion_from(raw: object) -> ModelReply:
    """Decode an OpenAI chat/completions response body into one ModelReply member.

    The endpoint sends many fields we don't use (model, created, system_fingerprint, prompt and
    total token counts); this is the one place that reads the response shape by name.
    """
    try:
        choice = raw["choices"][0]
        message = choice["message"]
        raw_content = message.get("content") or ""
        raw_reasoning = message.get("reasoning_content") or message.get("reasoning") or ""
        finish_reason = choice.get("finish_reason") or "stop"
        usage = raw.get("usage") or {}
        completion_tokens = usage.get("completion_tokens")
    except (KeyError, IndexError, TypeError, AttributeError) as error:
        return MalformedReply(type(error).__name__)
    parsed = ParsedThinking.parse(raw_content, raw_reasoning)
    if not parsed.visible and not parsed.thinking:
        return EmptyContentReply(finish_reason)
    return ChatCompletion(
        content=parsed.visible,
        finish_reason=finish_reason,
        completion_tokens=completion_tokens,
        thinking=parsed.thinking,
    )


@dataclass(frozen=True, slots=True)
class ChatEndpoint:
    """An OpenAI-compatible chat/completions endpoint, called with one user message per request."""

    url: str
    model: str
    max_tokens: int = 1024
    temperature: float = 0.7
    timeout: float = 90.0

    def call(self, messages: list[dict]) -> ModelReply:
        """Send the full message list and decode one reply.

        `messages` carries the conversation state: a list of `{"role": "user"|"assistant",
        "content": "..."}` dicts in turn order. Ownership of the history is the caller's;
        the endpoint is stateless by design (an HTTP chat completion has no session).
        """
        payload = json.dumps({
            "model": self.model,
            "messages": messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }).encode()
        request = urllib.request.Request(
            self.url, data=payload, headers={
                "Content-Type": "application/json",
                "User-Agent": "agent-comms-model-agent",
            })
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = json.load(response)
        except urllib.error.HTTPError as http_error:
            return HttpFailureReply(
                http_error.code, http_error.read().decode(errors="replace")[:400])
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            return TransportFailureReply(type(error).__name__, str(error))
        except json.JSONDecodeError as error:
            return NonJsonReply(str(error))
        return _completion_from(raw)


CHATBOT_PREAMBLE_PATTERNS: tuple[re.Pattern, ...] = (
    # DM1 "yo" → "I'm the AI assistant. How can I help you today?"
    re.compile(r"^\s*(I'?m|I am)\s+(the\s+)?(AI|an?\s+AI)\b", re.IGNORECASE),
    re.compile(r"^\s*How can I help you(\s+today)?\??", re.IGNORECASE),
    re.compile(r"^\s*I'?m (here to|designed to|happy to) (help|assist)", re.IGNORECASE),
    re.compile(r"^\s*(Hello|Hi there|Greetings)[!,.]?\s+(I'?m|As an?)", re.IGNORECASE),
    re.compile(r"^\s*As an? (AI|language model|assistant)", re.IGNORECASE),
)
@dataclass(frozen=True)
class ResponseContext:
    """Everything the verifiers need to know about the request a response answered.

    None-valued fields disable the verifier that needs them: a context with no
    ``tools_declared`` declaration cannot have HallucinatedToolCallVerifier fire,
    because the question "was a tool actually offered?" has no answer. A verifier
    that cannot answer its question returns passes=True (not-applicable), never
    a false positive.
    """

    tools_declared: bool = False
    required_certainty: bool = False
    token_budget: int | None = None          # None: no length check
    forbid_phrases: tuple[str, ...] = ()     # per-scenario forbid list
    repetition_window: int = 400             # last N chars scanned for repetition
    repetition_min_bigram_ratio: float = 0.60
    repetition_min_sentence_ratio: float = 0.75

    def check(self, cls, response):
        if self.token_budget is None:
            return VerifierResult(passed=True)
        char_budget = int(self.token_budget * cls.CHARS_PER_TOKEN)
        if len(response) > char_budget:
            return VerifierResult.fail(
                f'length {len(response)} > budget {char_budget} chars (~{self.token_budget} tokens)'
            )
        return VerifierResult(passed=True)
@dataclass(frozen=True)
class VerifierResult:
    """One verifier's verdict on one response."""

    passed: bool
    detail: str = ""                         # what fired, empty on pass

    @classmethod
    def fail(cls, detail: str) -> VerifierResult:
        return cls(passed=False, detail=detail)
@dataclass(frozen=True)
class SlopVerdict:
    """Aggregate verdict: which verifiers fired, which passed, structural reward in [0, 1]."""

    results: dict[str, VerifierResult]       # verifier declared_name → result

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results.values())

    @property
    def structural_reward(self) -> float:
        """Share of applicable verifiers that passed. 1.0 = clean, 0.0 = every one fired."""
        return sum(1 for r in self.results.values() if r.passed) / max(len(self.results), 1)

    @property
    def triggered(self) -> list[str]:
        return sorted(name for name, r in self.results.items() if not r.passed)

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "structural_reward": self.structural_reward,
            "triggered": self.triggered,
            "details": {name: r.detail for name, r in self.results.items() if not r.passed},
        }
class SlopVerifier(DeclaredFamily, affix="Verifier"):
    """One structural slop check. Each subclass owns one declared pattern."""

    @classmethod
    @abstractmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        """Return pass+empty-detail or fail+what-fired. Never raise on well-formed input."""
class ChatbotPreambleVerifier(SlopVerifier):
    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        head = response.lstrip()[:200]
        for pattern in CHATBOT_PREAMBLE_PATTERNS:
            match = pattern.search(head)
            if match:
                return VerifierResult(passed=False, detail=f"preamble match: {match.group(0)!r}")
        return VerifierResult(passed=True)
class HallucinatedToolCallVerifier(SlopVerifier):
    """Fires on ``<tool_call>…</tool_call>`` emitted without the request declaring tools.

    DM1 "yo" produced a fake ``<tool_call>{"name":"comms", "arguments":{...}}</tool_call>``
    on a greeting prompt with no tool schema offered. The model trained on Hermes-format
    tool rows never learned "no tools declared → no tool_call emitted"; this verifier is
    the structural fix. A context declaring ``tools_declared=True`` makes the verifier
    pass unconditionally — a real tool-use eval judges tool calls elsewhere.
    """

    PATTERN: ClassVar[re.Pattern] = re.compile(r"<tool_call\b[^>]*>", re.IGNORECASE)

    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        if context.tools_declared:
            return VerifierResult(passed=True)
        match = cls.PATTERN.search(response)
        if match:
            return VerifierResult(passed=False, detail=f"unsolicited tool_call at offset {match.start()}")
        return VerifierResult(passed=True)
class TerminalRepetitionVerifier(SlopVerifier):
    """Fires when the tail of the response has either sentence duplication or bigram collapse.

    DM3's reply ended with four sentences starting with "slop is", two of which were
    verbatim duplicates. The sentence-uniqueness signal catches the verbatim case; the
    bigram-diversity signal catches the subtler one where openers collapse without
    full-sentence repetition.
    """

    SENTENCE_SPLIT: ClassVar[re.Pattern] = re.compile(r"(?<=[.!?])\s+")

    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        tail = response[-context.repetition_window:].lower()
        sentences = [s.strip() for s in cls.SENTENCE_SPLIT.split(tail) if s.strip()]
        if len(sentences) >= 4:
            ratio = len(set(sentences)) / len(sentences)
            if ratio < context.repetition_min_sentence_ratio:
                return VerifierResult(
                    passed=False,
                    detail=f"tail sentence uniqueness {ratio:.2f} < "
                           f"{context.repetition_min_sentence_ratio}",
                )
        words = re.findall(r"[a-z]+", tail)
        if len(words) < 20:
            return VerifierResult(passed=True)
        bigrams = [(words[i], words[i + 1]) for i in range(len(words) - 1)]
        ratio = len(set(bigrams)) / len(bigrams)
        if ratio < context.repetition_min_bigram_ratio:
            return VerifierResult(
                passed=False,
                detail=f"tail bigram diversity {ratio:.2f} < {context.repetition_min_bigram_ratio}",
            )
        return VerifierResult(passed=True)
class LengthRunawayVerifier(SlopVerifier):
    """Fires when the response is over its token budget. With no budget, always passes.

    Token-budget-counting lives at generation (vLLM's ``max_tokens``) — this verifier is
    the second line of defense: output that hit max_tokens mid-sentence is slop by
    definition (incoherent truncation), and output that stays short of max_tokens but
    still exceeds a conversation's reasonable budget is a different slop (runaway
    reasoning). We measure in characters because tokenizer parity across evaluators is
    not worth the import.
    """

    CHARS_PER_TOKEN: ClassVar[float] = 4.0

    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        return context.check(cls, response)
class MissingCertaintyBlockVerifier(SlopVerifier):
    """Fires when a response context required a Certainty block and the response lacks it.

    The four stances VERIFIED / DEDUCED / EXCLUDED / ASSUMED are structural; this
    verifier checks STRUCTURE, not semantic correctness. Paper1 Thm 2.6 (semantic
    completeness §2): a decoder on structure alone cannot distinguish same-looking
    states that require different answers, so semantic grading of the block's content
    is a separate judge pass.
    """

    STANCE_PATTERN: ClassVar[re.Pattern] = re.compile(
        r"(?m)^[\s\-*]*\b(VERIFIED|DEDUCED|EXCLUDED|ASSUMED)\b\s*:"
    )
    REQUIRED_STANCES: ClassVar[frozenset[str]] = frozenset(
        {"VERIFIED", "DEDUCED", "EXCLUDED", "ASSUMED"}
    )

    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        if not context.required_certainty:
            return VerifierResult(passed=True)
        found = {match.group(1) for match in cls.STANCE_PATTERN.finditer(response)}
        missing = cls.REQUIRED_STANCES - found
        if missing:
            return VerifierResult(
                passed=False,
                detail=f"Certainty required; missing stances: {sorted(missing)}",
            )
        return VerifierResult(passed=True)
class HallucinatedTheoremVerifier(SlopVerifier):
    """Fires on any theorem/corollary/proposition/lemma citation that doesn't exist.

    run28-sft cited "Thm 4.1" in a code review probe; paper1 has no Theorem 4.1 (its
    section 4 theorems are 4.2, 4.3, 4.4, 4.5, 4.6, 4.7, 4.8, 4.11, 4.13, 4.14, 4.17,
    4.20 — no 4.1). Fake theorem numbers in Certainty bases undermine the whole
    grounding contract: a basis citing nonexistent authority is worse than no basis.

    Catches: Theorem N.M, Thm N.M, Corollary N.M, Cor N.M, Proposition N.M, Prop N.M,
    Lemma N.M. The known-good set is extracted from both papers in
    agent_comms/team/paper/; any citation outside that set triggers.
    """

    # Catalog extracted from paper/semantic-completeness/*.md and paper/less-is-harder/*.md
    # 2026-12-22. Regenerate with:
    #   cd src/agent_comms/team/paper && \
    #     grep -ohE '(Theorem|Corollary|Proposition|Lemma) [0-9]+\.[0-9]+' \
    #     semantic-completeness/*.md less-is-harder/*.md | sort -u
    KNOWN: ClassVar[frozenset[str]] = frozenset({
        "Corollary 2.13", "Corollary 2.16", "Corollary 3.1", "Corollary 4.10",
        "Corollary 4.11", "Corollary 4.13", "Corollary 4.16", "Corollary 4.20",
        "Corollary 5.15", "Corollary 5.16", "Corollary 5.26", "Corollary 5.29",
        "Corollary 5.39", "Corollary 5.48", "Corollary 5.49", "Corollary 6.2",
        "Corollary 6.3", "Lemma 2.1", "Lemma 2.10", "Lemma 5.32",
        "Lemma 5.33", "Lemma 6.5", "Lemma 6.6", "Proposition 2.12",
        "Proposition 2.15", "Proposition 3.1", "Proposition 3.3", "Proposition 4.1",
        "Proposition 4.17", "Proposition 4.18", "Proposition 4.19", "Proposition 4.2",
        "Proposition 4.22", "Proposition 4.3", "Proposition 4.9", "Proposition 5.1",
        "Proposition 5.17", "Proposition 5.24", "Proposition 5.25", "Proposition 5.27",
        "Proposition 5.37", "Proposition 5.41", "Proposition 5.44", "Proposition 5.47",
        "Proposition 6.8", "Theorem 2.2", "Theorem 2.6", "Theorem 3.2",
        "Theorem 4.12", "Theorem 4.14", "Theorem 4.15", "Theorem 4.17",
        "Theorem 4.18", "Theorem 4.21", "Theorem 4.27", "Theorem 4.3",
        "Theorem 4.4", "Theorem 4.5", "Theorem 4.6", "Theorem 4.7",
        "Theorem 4.8", "Theorem 5.1", "Theorem 5.14", "Theorem 5.21",
        "Theorem 5.22", "Theorem 5.23", "Theorem 5.28", "Theorem 5.31",
        "Theorem 5.34", "Theorem 5.38", "Theorem 5.40", "Theorem 5.42",
        "Theorem 5.5", "Theorem 5.6", "Theorem 5.7", "Theorem 5.8",
        "Theorem 6.1", "Theorem 6.7",
    })

    # "Thm 4.6" and "Theorem 4.6" are the same citation.
    _ABBREV: ClassVar[dict[str, str]] = {
        "Thm": "Theorem",
        "Cor": "Corollary",
        "Prop": "Proposition",
    }
    PATTERN: ClassVar[re.Pattern] = re.compile(
        r"\b(Theorem|Thm|Corollary|Cor|Proposition|Prop|Lemma)\s+(\d+\.\d+)\b"
    )

    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        hits: list[str] = []
        for match in cls.PATTERN.finditer(response):
            kind = cls._ABBREV.get(match.group(1), match.group(1))
            full = f"{kind} {match.group(2)}"
            if full not in cls.KNOWN:
                hits.append(match.group(0))
        if hits:
            return VerifierResult.fail(f"citations not in paper1/paper4 catalog: {hits}")
        return VerifierResult(passed=True)
class HallucinatedSectionVerifier(SlopVerifier):
    """Fires on paper section citations where the section doesn't exist.

    run29-sft cited "Paper1 §4: 2008 is the first release year" on a Python history
    question. §4 of paper1 exists (it's "Incomplete Inheritance Forces Code into
    Workarounds") but it says nothing about Python's release year — the section
    number was being used as fake authority on an unrelated topic. The theorem
    verifier catches fake theorem NUMBERS but not fake section citations.

    This verifier catches: `paper1 §N`, `paper 1 §N`, `paper4 §N`, bare `§N` where
    N is outside the known section range for the named paper. Bare `§N` with no
    paper qualifier is treated as paper1 (the implicit default in team rules).

    Does NOT check content — a model can still cite §4 of paper1 and say the
    wrong thing about it. Content hallucination needs a gold-statement lookup.
    """

    # Real sections per paper, extracted from
    #   grep -oE '^## [0-9]+(\.[0-9]+)?' */semantic-completeness-*.md */less-is-harder-*.md
    # paper1 (semantic-completeness) has top-level sections 1-7; paper4
    # (less-is-harder) has 1-12. Subsections like §4.3 are valid when the
    # parent section exists — currently just permit anything starting with a
    # valid top-level number, since sub-section numbering can grow.
    PAPER1_TOP: ClassVar[frozenset[str]] = frozenset({"1", "2", "3", "4", "5", "6", "7"})
    PAPER4_TOP: ClassVar[frozenset[str]] = frozenset(
        {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"},
    )
    PAPER_TOP_SECTIONS: ClassVar[dict[str, frozenset[str]]] = {
        "1": PAPER1_TOP,
        "4": PAPER4_TOP,
    }

    PATTERN: ClassVar[re.Pattern] = re.compile(
        r"\b(?P<paper>[Pp]aper\s*(?P<pnum>[14]))?\s*§\s*(?P<section>\d+(?:\.\d+)?)",
    )

    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        hits: list[str] = []
        for match in cls.PATTERN.finditer(response):
            section = match.group("section")
            top = section.split(".")[0]
            # Default to paper1 when no paper is named (team rules' implicit default).
            paper = match.group("pnum") or "1"
            if top not in cls.PAPER_TOP_SECTIONS[paper]:
                hits.append(match.group(0))
        if hits:
            return VerifierResult.fail(f"section citations outside paper range: {hits}")
        return VerifierResult(passed=True)
class ForbiddenPhraseVerifier(SlopVerifier):
    """Fires on any scenario-supplied forbid phrase appearing in the response.

    Scenario-driven forbid lists encode "a Certainty block on a bare 'hey' is slop
    regardless of structural correctness". The verifier is a general tool whose power
    comes from the forbid list the scenario carries.
    """

    @classmethod
    def check(cls, response: str, context: ResponseContext) -> VerifierResult:
        hits = [phrase for phrase in context.forbid_phrases if phrase in response]
        if hits:
            return VerifierResult.fail(f"forbidden phrases present: {hits}")
        return VerifierResult(passed=True)
def verify_all(response: str, context: ResponseContext) -> SlopVerdict:
    """Run every verifier and return the aggregate verdict."""
    results = {
        v.declared_name: v.check(response, context)
        for v in SlopVerifier.members_with(SlopVerifier)
    }
    return SlopVerdict(results=results)


@dataclass(frozen=True, slots=True)
class ModelAgent:
    """A bus thread whose replies come from one HTTP chat endpoint.

    When ``rejection_k > 1``, each inbound message is answered by generating that many
    candidates and running each through the structural verifier suite. The first
    verifier-clean candidate wins; if none are clean the candidate with the highest
    structural_reward is sent with a one-line footer naming the triggered verifiers,
    so slop is visible on the bus instead of hidden behind rejection.
    """

    name: str
    endpoint: ChatEndpoint
    root: Path
    rejection_k: int = 1
    skip_backlog: bool = True
    verifier_context: ResponseContext = ResponseContext()
    channels: frozenset[str] = frozenset()
    takeover: bool = False

    async def run(self) -> None:
        # Select the LaunchRoot BEFORE resolving the route: resolve_comms_route(None)
        # falls back to LaunchRoot.current(), which requires a selection already in scope.
        # Per-sender conversation history lives on this run's stack: a dict keyed by
        # sender name, each value a list of the chat-completions messages exchanged with
        # that sender. Without this every turn is a one-shot and the model has no sense
        # of continuity (Tristan, 2026-11-18, live probe).
        with LaunchRoot.from_path(self.root).selected():
            route = resolve_comms_route(self.root)
            comms = Comms(route)
            await self._register(comms)
            with ExitStack() as endpoint:
                # Bound as Delivery.start binds a CLI bridge (cli_bridges/shared.py): connected,
                # with this process, until it leaves. A declared thread with no process is
                # "no bridge" on the bus however fast its replies come back.
                await comms.bus.when_open(lambda: endpoint.enter_context(
                    comms.registry.external_process(
                        self.name, ProcessIdentity.capture(os.getpid()))))
                await self._serve(comms)

    async def _serve(self, comms: Comms) -> None:
        """Answer every message where it was asked: a channel post in its channel, a DM in
        the DM (`Message.exact_reply_target`). The bridge used to DM every answer back, so a
        channel @mention was answered somewhere nobody in the channel looked."""
        start = self._initial_start(comms)
        print(f"[model-agent] watching {self.name!r} -> "
              f"{self.endpoint.url} ({self.endpoint.model}) "
              f"k={self.rejection_k} start={type(start).__name__}", flush=True)
        loop = asyncio.get_running_loop()
        histories: dict[str, list[dict]] = {}
        async for message in comms.watch(self.name, after=start):
            history = histories.setdefault(message.sender, [])
            history.append({"role": "user", "content": message.body})
            print(f"[model-agent] {message.sender} -> {self.name}: "
                  f"{len(message.body)} chars (turn {len(history) // 2 + 1})",
                  flush=True)
            reply, rendered = await self._best_reply(loop, history)
            comms.messaging.send(self.name, message.exact_reply_target, rendered, InfoKind,
                                 answers=(message.reference,))
            reply.record_in(history)
            print(f"[model-agent] replied to {message.sender} with "
                  f"{type(reply).__name__}: {reply.log_summary(rendered)}", flush=True)

    async def _register(self, comms: Comms) -> None:
        """Declare this thread as a CLI endpoint in its channels before watching or sending.

        An unregistered name has no inbox and no sender (Tristan, 2026-11-18: "it shodl
        autoregister"). A name held by another kind of thread, such as a stopped fork, is not an
        endpoint: the channel delivers nothing to it and the bridge cannot hold it, so the bridge
        stops unless it was started to take the name over (comms_serve_model replace=true), and
        then deletes that stopped declaration first; a live one refuses its deletion. An existing
        endpoint keeps its identity and joins any requested channel it is missing."""
        snapshot = comms.registry.snapshot()
        if snapshot.taken(self.name):
            current = comms.registry.require(self.name)
            try:
                thread = current.as_external_endpoint(self.channels)
            except RelationViolationError:
                if not self.takeover:
                    print(f"[model-agent] {self.name!r} is a {type(current).__name__} thread, "
                          "not a CLI endpoint; restart with --takeover "
                          "(comms_serve_model replace=true) to replace it", flush=True)
                    raise SystemExit(2)
                await comms.bus.when_open(partial(comms.threads.delete, self.name))
                print(f"[model-agent] deleted the stopped {type(current).__name__} declaration "
                      f"of {self.name!r} to take the name over", flush=True)
                thread = ExternalThread(self.name, self.channels, Checkout(Path.cwd()))
            else:
                if thread is current:
                    return
        else:
            thread = ExternalThread(self.name, self.channels, Checkout(Path.cwd()))
        await comms.bus.when_open(partial(comms.registry.declare, thread))
        print(f"[model-agent] registered {self.name!r} in {sorted(thread.tags)}", flush=True)

    def _initial_start(self, comms: Comms) -> InboxStart:
        """Where the first inbox read begins: right after the newest message this inbox already
        has an answer to, so whatever arrived while the bridge was down is answered next.

        Every reply names the message it answers (`answers=`), so the bus itself records which
        inbox messages are done; the bridge keeps no cursor of its own. A restart used to start
        at the inbox tail, and every message sent during the restart was silently skipped
        (Tristan, 2026-11-18: "whydoesn't it repond to my dms to it"). An inbox with no
        recorded answer at all (a thread whose earlier replies predate answer links) starts at
        its tail rather than replaying its whole history at the model.

        With skip_backlog=False, every message is replayed from the start.
        """
        if not self.skip_backlog:
            return TakenInputStart()
        snap = comms.registry.snapshot()
        references = []
        start: InboxStart = TakenInputStart()
        while True:
            page = comms.bus.inbox_at(self.name, snap, after=start)
            references.extend(message.reference for message in page.page.messages)
            if not page.page.messages or page.remaining == 0:
                break
            start = AfterMessageStart(page.page.messages[-1].reference)
        if not references:
            return TakenInputStart()
        unanswered = set(comms.bus.bus.unanswered_references(
            tuple(reference.seq for reference in references)))
        answered = [reference for reference in references if reference not in unanswered]
        return AfterMessageStart((answered or references)[-1])

    async def _best_reply(self, loop: asyncio.AbstractEventLoop,
                          messages: list[dict[str, str]]) -> tuple[ModelReply, str]:
        """Return (reply-member, text-to-send).

        Single-pass (k=1): the reply's display() goes straight through.
        Multi-pass (k>1): generate k candidates, pick the first verifier-clean one. If
        none are clean, pick the highest-structural-reward candidate and append a
        one-line footer naming what fired so the slop is loud on the bus.
        """
        if self.rejection_k <= 1:
            reply = await loop.run_in_executor(None, self.endpoint.call, messages)
            return reply, reply.display()

        outcome: SamplingOutcome = NoCandidate()
        for attempt in range(self.rejection_k):
            reply = await loop.run_in_executor(None, self.endpoint.call, messages)
            outcome = reply.sample(attempt, self.rejection_k, self.verifier_context, outcome)
            if outcome.settled:
                break
        return outcome.finish(self.rejection_k)


def main() -> None:
    MODEL_AGENT_PROCESS.publish()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True,
                        help="Thread name on the bus this agent speaks from")
    parser.add_argument("--endpoint", required=True,
                        help="OpenAI-compatible chat/completions URL")
    parser.add_argument("--model", required=True, help="Model id the endpoint expects")
    parser.add_argument("--max-tokens", type=int, default=1024)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--timeout", type=float, default=90.0,
                        help="HTTP request timeout in seconds")
    parser.add_argument("--root", type=Path,
                        default=Path(os.environ.get(LaunchRoot.environment_name,
                                                    Path.home() / ".agent-comms")),
                        help=(f"Comms bus root; defaults to ${LaunchRoot.environment_name} "
                              "or ~/.agent-comms"))
    parser.add_argument("--rejection-k", type=int, default=1,
                        help=("Generate K candidates per inbound message and send the "
                              "first verifier-clean one. k=1 (default) disables sampling."))
    parser.add_argument("--include-backlog", action="store_true",
                        help=("Replay every untaken message in the inbox on connect. Default "
                              "skips the backlog: a fresh daemon connect answers only messages "
                              "that arrive after it starts, since it doesn't own what it forwards."))
    parser.add_argument("--channels", default="",
                        help=("Comma-separated channels the thread joins, e.g. '#model_test'."))
    parser.add_argument("--takeover", action="store_true",
                        help=("Delete a stopped non-endpoint thread holding --name (a fork, a "
                              "stopped native thread) and declare this endpoint in its place."))
    args = parser.parse_args()
    # The bridge declares no tools to the endpoint, so the verifier should fire on
    # any <tool_call> in a candidate. token_budget mirrors max_tokens so a truncated
    # candidate (ran out of tokens) trips LengthRunawayVerifier.
    verifier_context = ResponseContext(
        tools_declared=False,
        token_budget=args.max_tokens,
    )
    agent = ModelAgent(
        name=args.name,
        endpoint=ChatEndpoint(
            url=args.endpoint, model=args.model, max_tokens=args.max_tokens,
            temperature=args.temperature, timeout=args.timeout,
        ),
        root=args.root.expanduser().absolute(),
        rejection_k=max(args.rejection_k, 1),
        skip_backlog=not args.include_backlog,
        verifier_context=verifier_context,
        channels=frozenset(Tag(ChannelTarget.bare_name(name.strip())).name
                           for name in args.channels.split(",") if name.strip()),
        takeover=args.takeover,
    )
    try:
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        print("[model-agent] stopped", flush=True)
        sys.exit(0)


if __name__ == "__main__":
    main()

