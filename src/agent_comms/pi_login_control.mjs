/** A login-only native UI. Never start the general CLI's command or agent loop. */
import {
  createAgentSessionFromServices,
  createAgentSessionRuntime,
  createAgentSessionServices,
  getAgentDir,
  InteractiveMode,
  SessionManager,
  SettingsManager,
} from "@earendil-works/pi-coding-agent";

const { isCommandConfigValue } = await import(new URL(
  "core/resolve-config-value.js", import.meta.resolve("@earendil-works/pi-coding-agent"),
));

class LoginMode extends InteractiveMode {
  loginTimer;

  // The parent enables external editors, model selection and other app actions.
  // Its startup clear/exit bindings and each native auth dialog suffice here.
  setupKeyHandlers() {}

  setupEditorSubmitHandler() {
    super.setupEditorSubmitHandler();
    const submit = this.defaultEditor.onSubmit;
    this.defaultEditor.onSubmit = (text) => {
      const command = text.trim();
      // Decode only native auth commands before native !shell/builtin dispatch.
      if (!/^\/(?:login(?: [^\r\n]*)?|logout)$/.test(command)) {
        this.editor.setText("");
        this.showWarning("This session only accepts /login or /logout. Ctrl+D closes it.");
        return;
      }
      return submit(command);
    };
  }

  async showAuthPrompt(dialog, prompt, providerId) {
    const response = await super.showAuthPrompt(dialog, prompt, providerId);
    if (isCommandConfigValue(response.trim())) {
      throw new Error("Command-based credentials are not allowed in this login terminal.");
    }
    return response;
  }

  // Login has no general command hints, onboarding game or agent-message loop.
  shouldShowStartupHeader() { return false; }
  playRadius() { return false; }

  async run() {
    await this.init();
    const provider = process.env.AGENT_COMMS_LOGIN_PROVIDER || "";
    this.editor.setText(`/login${provider ? ` ${provider}` : ""}`);
    this.showStatus("Press Enter to sign in using Pi. Ctrl+D closes this login session.");
    this.ui.requestRender();
    const registry = this.session.modelRuntime;
    if (provider && !registry.getProviderAuthStatus(provider).configured) {
      this.loginTimer = setInterval(() => {
        if (registry.getProviderAuthStatus(provider).configured) this.shutdown();
      }, 300);
    }
    await this.getUserInput();
    throw new Error("A login-only native session must never return agent input");
  }

  async shutdown() {
    clearInterval(this.loginTimer);
    return super.shutdown();
  }
}

const cwd = process.cwd();
const agentDir = getAgentDir();
const settingsManager = SettingsManager.inMemory();
const runtime = await createAgentSessionRuntime(async ({ cwd, sessionManager, sessionStartEvent }) => {
  const services = await createAgentSessionServices({
    cwd,
    agentDir,
    settingsManager,
    resourceLoaderOptions: {
      noExtensions: true,
      noSkills: true,
      noPromptTemplates: true,
      noThemes: true,
      noContextFiles: true,
    },
    resourceLoaderReloadOptions: { resolveProjectTrust: async () => false },
  });
  return {
    ...(await createAgentSessionFromServices({
      services,
      sessionManager,
      sessionStartEvent,
      noTools: true,
    })),
    services,
    diagnostics: services.diagnostics,
  };
}, { cwd, agentDir, sessionManager: SessionManager.inMemory(cwd) });
try {
  await new LoginMode(runtime).run();
} finally {
  await runtime.dispose();
}
// This module runs as a declared Node import. Never fall through to cli.js.
process.exit(0);
