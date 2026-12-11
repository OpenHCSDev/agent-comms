/** Native session history storage. JSONL is authority; SQLite contains rebuildable selectors only. */
import { closeSync, fstatSync, mkdirSync, mkdtempSync, openSync, readSync, rmSync, statSync, unlinkSync } from 'node:fs';
import { homedir } from 'node:os';
import { join, resolve } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { getHeapStatistics } from 'node:v8';
import { projectSessionContext, sessionEntryToContextMessages } from './session-manager.js';

function revision(stat) {
    return `${stat.dev}:${stat.ino}:${stat.size}:${stat.mtimeNs}:${stat.ctimeNs}`;
}

/** One entry's selectors, never its message body or summary. */
export class EntryMetadata {
    constructor(entry, sequence, offset = 0, length = 0) {
        this.id = entry.id;
        this.parentId = entry.parentId;
        this.type = entry.type;
        this.sequence = sequence;
        this.offset = offset;
        this.length = length;
        this.role = entry.message?.role ?? null;
        this.inputId = entry.message?.inputId ?? null;
        this.inputDigest = entry.message?.inputDigest ?? null;
        this.firstKeptEntryId = entry.firstKeptEntryId ?? null;
        this.contextMessageCount = sessionEntryToContextMessages(entry).length;
        this.model = entry.type === 'model_change'
            ? { provider: entry.provider, modelId: entry.modelId }
            : this.role === 'assistant' ? { provider: entry.message.provider, modelId: entry.message.model } : null;
        this.thinkingLevel = entry.type === 'thinking_level_change' ? entry.thinkingLevel : null;
        this.label = entry.type === 'label' ? { targetId: entry.targetId, label: entry.label ?? null, timestamp: entry.timestamp } : null;
    }
    get liveLabel() { return this.label?.label ? this.label : undefined; }
    static fromIndex(row) {
        if (!row) return undefined;
        return Object.assign(Object.create(EntryMetadata.prototype), JSON.parse(row.selectors));
    }
}

export class StoreAvailability {
    constructor() { if (new.target === StoreAvailability) throw new TypeError('Concrete store availability required'); }
    requireOpen() { throw new Error('Concrete store availability required'); }
    closed(cause) { return new UnavailableStore(cause); }
}
export class AvailableStore extends StoreAvailability {
    requireOpen() {}
}
export class UnavailableStore extends StoreAvailability {
    constructor(cause) { super(); this.cause = cause; }
    requireOpen() { throw new Error('Native session store unusable; reopen validated disk, never replay', {cause:this.cause}); }
    closed() { return this; }
}

/** Shared integrity, ancestry and context selection. Implementations own only storage. */
export class EntryStore {
    #availability = new AvailableStore();
    #sessionNameKnown = false;
    #sessionNameSequence = -1;
    #sessionName;
    #settings;
    observeSessionInfo(entry, sequence) {
        if (entry.type === 'session_info' && sequence > this.#sessionNameSequence) {
            this.#sessionName = entry.name?.trim() || undefined;
            this.#sessionNameSequence = sequence;
            this.#sessionNameKnown = true;
        }
    }
    observeEntry(entry, metadata) {
        this.observeSessionInfo(entry, metadata.sequence);
        if (this.#settings && entry.parentId === this.#settings.leafId) {
            const previous = this.#settings.value;
            this.#settings = {leafId: entry.id, value: {
                model: metadata.model ?? previous.model,
                thinkingLevel: metadata.thinkingLevel ?? previous.thinkingLevel,
            }};
        }
    }
    get sessionName() {
        this.assertCurrent();
        if (!this.#sessionNameKnown) {
            for (const meta of this.metadataEntries()) if (meta.type === 'session_info') {
                this.observeSessionInfo(this.get(meta.id), meta.sequence);
                break;
            }
            this.#sessionNameKnown = true;
        }
        return this.#sessionName;
    }
    constructor() {
        if (new.target === EntryStore) throw new TypeError('EntryStore requires a concrete storage owner');
    }
    get header() { throw new Error('EntryStore.header must be implemented'); }
    get lastId() { throw new Error('EntryStore.lastId must be implemented'); }
    get entryCount() { throw new Error('EntryStore.entryCount must be implemented'); }
    metadata(id) { throw new Error('EntryStore.metadata must be implemented'); }
    get(id) { throw new Error('EntryStore.get must be implemented'); }
    *metadataEntries() { throw new Error('EntryStore.metadataEntries must be implemented'); }
    *chronologicalMetadata() { throw new Error('EntryStore.chronologicalMetadata must be implemented'); }
    *branchMetadata(leafId = this.lastId, firstId = null) {
        const selected = new Set();
        let first;
        for (const meta of this.ancestors(leafId)) {
            selected.add(meta.id);
            first = meta;
            if (meta.id === firstId) break;
        }
        if (first) for (const meta of this.chronologicalMetadata(first.id))
            if (selected.has(meta.id)) yield meta;
    }
    append(entry) { throw new Error('EntryStore.append must be implemented'); }
    committedAppend(entry, file) { throw new Error('EntryStore.committedAppend must be implemented'); }
    storedAt(file) { throw new Error('EntryStore.storedAt must be implemented'); }
    /** The store over ``file`` once its writer synced it: what it holds then stays on disk. */
    syncedAt(file) { return this.storedAt(file).syncedAt(file); }
    /** Whether a sync already covers this entry's bytes. Nothing held in memory is covered. */
    durable(meta) { return false; }
    close() { throw new Error('EntryStore.close must be implemented'); }
    assertCurrent() { throw new Error('Persisted native session observation required'); }
    assertUsable() { this.#availability.requireOpen(); }
    invalidate(cause) { this.#availability = this.#availability.closed(cause); }
    has(id) { return this.metadata(id) !== undefined; }
    validate(entry) {
        if (!entry || typeof entry !== 'object' || Array.isArray(entry) ||
            typeof entry.type !== 'string' || entry.type === 'session' ||
            typeof entry.id !== 'string' || !entry.id || entry.id === this.header.id ||
            !(entry.parentId === null || typeof entry.parentId === 'string'))
            throw new Error('Invalid native entry identity or ancestry');
        if (entry.type === 'message' && (!entry.message || typeof entry.message !== 'object' ||
            typeof entry.message.role !== 'string')) throw new Error('Invalid native message entry');
    }
    static validateHeader(header) {
        if (!header || header.type !== 'session' || header.version !== 3 ||
            typeof header.id !== 'string' || !header.id)
            throw new Error('Strict native v3 session header required');
        return header;
    }
    *entries() { for (const meta of this.chronologicalMetadata()) yield this.get(meta.id); }
    *fileEntries() { yield this.header; yield* this.entries(); }
    *branch(leafId = this.lastId) { for (const meta of this.branchMetadata(leafId)) yield this.get(meta.id); }
    *ancestors(leafId = this.lastId) {
        let meta = leafId === null ? undefined : this.metadata(leafId);
        while (meta) {
            yield meta;
            if (meta.parentId === null) return;
            const parent = this.metadata(meta.parentId);
            if (!parent || parent.sequence >= meta.sequence) throw new Error('Invalid native entry ancestry');
            meta = parent;
        }
    }
    branchContains(leafId, id) {
        for (const meta of this.ancestors(leafId)) if (meta.id === id) return true;
        return false;
    }
    commonAncestor(leftId, rightId) {
        let left = leftId === null ? undefined : this.metadata(leftId);
        let right = rightId === null ? undefined : this.metadata(rightId);
        while (left && right) {
            if (left.id === right.id) return left.id;
            if (left.sequence > right.sequence) left = this.metadata(left.parentId);
            else right = this.metadata(right.parentId);
        }
        return null;
    }
    latestMetadata(leafId, type) {
        for (const meta of this.ancestors(leafId)) if (meta.type === type) return meta;
        return undefined;
    }
    latest(leafId, type) {
        const meta = this.latestMetadata(leafId, type);
        return meta ? this.get(meta.id) : undefined;
    }
    *settingsMetadata(leafId = this.lastId) { yield* this.ancestors(leafId); }
    contextSettings(leafId = this.lastId, {model = null, thinkingLevel = null} = {}) {
        this.assertCurrent();
        const unseeded = model === null && thinkingLevel === null;
        if (unseeded && this.#settings?.leafId === leafId) return structuredClone(this.#settings.value);
        if (model === null || thinkingLevel === null) {
            for (const meta of this.settingsMetadata(leafId)) {
                model ??= meta.model;
                thinkingLevel ??= meta.thinkingLevel;
                if (model !== null && thinkingLevel !== null) break;
            }
        }
        const value = { model, thinkingLevel };
        if (unseeded) this.#settings = {leafId, value};
        return structuredClone(value);
    }
    *contextMetadata(leafId = this.lastId) {
        this.assertCurrent();
        try {
            const compaction = this.latestMetadata(leafId, 'compaction');
            if (!compaction) { yield* this.branchMetadata(leafId); return; }
            yield compaction;
            for (const meta of this.keptMetadata(leafId, compaction))
                if (!(meta.sequence < compaction.sequence && meta.role === 'system')) yield meta;
        } finally { this.assertCurrent(); }
    }
    *keptMetadata(leafId = this.lastId, compaction = this.latestMetadata(leafId, 'compaction')) {
        // The same original floor owns both canonical and recent-only views.
        if (!compaction) throw new Error('Kept-source view requires an original compaction floor');
        for (const meta of this.branchMetadata(leafId, compaction.firstKeptEntryId ?? compaction.id))
            if (meta.id !== compaction.id) yield meta;
    }
    *contextEntries(leafId = this.lastId) {
        for (const meta of this.contextMetadata(leafId)) yield this.get(meta.id);
    }
    *contextBranch(leafId = this.lastId) {
        const entries = this.contextEntries(leafId);
        const first = entries.next();
        if (first.done) return;
        const checkpoint = first.value;
        if (checkpoint.type !== 'compaction') {
            yield checkpoint;
            yield* entries;
            return;
        }
        const boundary = this.metadata(checkpoint.id).sequence;
        let pending = checkpoint;
        for (const entry of entries) {
            if (pending && this.metadata(entry.id).sequence > boundary) {
                yield pending;
                pending = undefined;
            }
            yield entry;
        }
        if (pending) yield pending;
    }
    buildSessionProjection(leafId = this.lastId) {
        const {model, thinkingLevel} = this.contextSettings(leafId);
        return projectSessionContext(this.contextEntries(leafId), {model, thinkingLevel: thinkingLevel ?? 'off'});
    }
    contextMessageCount(leafId = this.lastId) {
        return this.buildSessionProjection(leafId).messages.length;
    }
    *trackedMetadata() {
        for (const meta of this.metadataEntries()) if (meta.inputId !== null) yield meta;
    }
    trackedInputMetadata(inputId) {
        for (const meta of this.trackedMetadata()) if (meta.inputId === inputId) return meta;
        return undefined;
    }
    *trackedInputs() { for (const meta of this.trackedMetadata()) yield this.get(meta.id); }
    trackedInput(inputId) {
        const meta = this.trackedInputMetadata(inputId);
        return meta ? this.get(meta.id) : undefined;
    }
    *children(parentId) {
        for (const meta of this.chronologicalMetadata())
            if (meta.parentId === parentId) yield this.get(meta.id);
    }
    *labels() {
        const seen = new Set();
        for (const meta of this.metadataEntries()) {
            if (!meta.label || seen.has(meta.label.targetId)) continue;
            seen.add(meta.label.targetId);
            const label = meta.liveLabel;
            if (label) yield label;
        }
    }
    label(id) {
        for (const meta of this.metadataEntries()) if (meta.label?.targetId === id)
            return meta.liveLabel;
        return undefined;
    }
}

/** A re-iterable branch suffix, excluding its ancestor boundary. */
export class EntryBranchRange {
    constructor(store, leafId, ancestorId = null) {
        this.store = store;
        this.leafId = leafId;
        this.ancestorId = ancestorId;
        this.start = ancestorId === null ? -1 : store.metadata(ancestorId).sequence;
    }
    *[Symbol.iterator]() {
        for (const meta of this.store.branchMetadata(this.leafId, this.ancestorId)) {
            if (meta.sequence > this.start) yield this.store.get(meta.id);
        }
    }
    *newestFirst() {
        for (const meta of this.store.ancestors(this.leafId)) {
            if (meta.sequence <= this.start) break;
            yield this.store.get(meta.id);
        }
    }
    isEmpty() { return this.leafId === null || this.store.metadata(this.leafId).sequence <= this.start; }
}

export class MemoryEntryStore extends EntryStore {
    #header;
    #entries = [];
    #metadata = new Map();
    constructor(header, entries = []) {
        super();
        this.#header = EntryStore.validateHeader(header);
        for (const entry of entries) this.append(entry);
    }
    get header() { this.assertUsable(); return this.#header; }
    get lastId() { this.assertUsable(); return this.#entries.at(-1)?.id ?? null; }
    get entryCount() { this.assertUsable(); return this.#entries.length; }
    get(id) {
        const meta = this.metadata(id);
        return meta ? this.#entries[meta.sequence - 1] : undefined;
    }
    metadata(id) { this.assertUsable(); return this.#metadata.get(id); }
    assertCurrent() { this.assertUsable(); }
    *metadataEntries() {
        this.assertUsable();
        for (let i = this.#entries.length - 1; i >= 0; i--)
            yield this.#metadata.get(this.#entries[i].id);
    }
    *chronologicalMetadata(firstId = null) {
        this.assertUsable();
        const start = firstId === null ? 0 : this.metadata(firstId).sequence - 1;
        for (let i = start; i < this.#entries.length; i++)
            yield this.#metadata.get(this.#entries[i].id);
    }
    append(entry) {
        this.validate(entry);
        if (this.#metadata.has(entry.id) || entry.parentId !== null && !this.has(entry.parentId))
            throw new Error('Invalid native entry identity or ancestry');
        const sequence = this.#entries.length + 1;
        const metadata = new EntryMetadata(entry, sequence);
        this.#metadata.set(entry.id, metadata);
        this.#entries.push(entry);
        this.observeEntry(entry, metadata);
    }
    committedAppend(entry, file) {
        if (file) return this.storedAt(file);
        this.append(entry); return this;
    }
    storedAt(file) {
        const store = new DiskEntryStore(file);
        this.close();
        return store;
    }
    close() { this.invalidate(); this.#entries.length = 0; this.#metadata.clear(); }
}

/** Disk-backed, bounded-page selector index; payloads remain exclusively in the native JSONL. */
export class DiskEntryStore extends EntryStore {
    #fd;
    #db;
    #header;
    #last = null;
    #revision;
    #extent = 0;
    #synced = 0;
    #entryCount;
    #context = new Map();
    #metadata;
    #input;
    #label;
    #labels;
    #children;
    #insert;
    #lines;
    #headerEnd;
    constructor(file, { indexDirectory = join(homedir(), '.cache', 'agent-comms', 'session-indexes') } = {}) {
        super();
        this.file = resolve(file);
        mkdirSync(indexDirectory, { recursive: true, mode: 0o700 });
        const directory = mkdtempSync(join(indexDirectory, 'open-'));
        const index = join(directory, 'entries.sqlite');
        try {
            this.#fd = openSync(this.file, 'r');
            this.#db = new DatabaseSync(index);
            this.#db.exec('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA mmap_size=0; PRAGMA locking_mode=EXCLUSIVE;');
            this.#db.exec(`CREATE TABLE entries(sequence INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL,
                parent TEXT, type TEXT NOT NULL, offset INTEGER NOT NULL, length INTEGER NOT NULL,
                input_id TEXT, selectors TEXT NOT NULL);
                CREATE INDEX entry_input ON entries(input_id);
                CREATE INDEX entry_parent ON entries(parent,sequence);
                CREATE INDEX entry_label ON entries(json_extract(selectors,'$.label.targetId'),sequence DESC);`);
            // SQLite has initialized and owns an exclusive open inode. Derived pages
            // live on persistent disk, but no pathname survives reader exit or SIGKILL.
            unlinkSync(index);
            rmSync(directory, {recursive:true});
            this.#metadata = this.#db.prepare('SELECT selectors FROM entries WHERE id=?');
            this.#input = this.#db.prepare('SELECT selectors FROM entries WHERE input_id=? ORDER BY sequence DESC LIMIT 1');
            this.#label = this.#db.prepare("SELECT selectors FROM entries WHERE json_extract(selectors,'$.label.targetId')=? ORDER BY sequence DESC LIMIT 1");
            this.#labels = this.#db.prepare(`SELECT selectors FROM (
                SELECT selectors, row_number() OVER (
                    PARTITION BY json_extract(selectors,'$.label.targetId') ORDER BY sequence DESC
                ) AS position FROM entries INDEXED BY entry_label
                WHERE json_extract(selectors,'$.label.targetId') IS NOT NULL
            ) WHERE position=1`);
            this.#children = this.#db.prepare('SELECT id FROM entries WHERE parent IS ? ORDER BY sequence');
            this.#insert = this.#db.prepare('INSERT INTO entries VALUES(?,?,?,?,?,?,?,?)');
            this.refresh();
        } catch (error) {
            this.close();
            rmSync(directory, { recursive: true, force: true });
            throw error;
        }
    }
    get header() { this.assertUsable(); return this.#header; }
    get lastId() { this.assertUsable(); return this.#last; }
    get entryCount() {
        this.assertCurrent();
        if (this.#entryCount === undefined) {
            while (this.#readPrevious()) {}
            this.#entryCount = this.#db.prepare('SELECT count(*) AS count FROM entries').get().count;
            this.assertCurrent();
        }
        return this.#entryCount;
    }
    get revision() { this.assertUsable(); return this.#revision; }
    #find(statement, key) {
        this.assertUsable();
        let row = statement.get(key);
        if (!row) {
            this.assertCurrent();
            while (this.#readPrevious()) {
                row = statement.get(key);
                if (row) break;
            }
            this.assertCurrent();
        }
        return EntryMetadata.fromIndex(row);
    }
    metadata(id) { return id === null || id === this.#header.id ? undefined : this.#find(this.#metadata, id); }
    *metadataEntries() {
        this.assertCurrent();
        let ceiling = Number.MAX_SAFE_INTEGER;
        try {
            const page = this.#db.prepare('SELECT sequence,selectors FROM entries WHERE sequence < ? ORDER BY sequence DESC');
            for (;;) {
                for (const row of page.iterate(ceiling)) {
                    ceiling = row.sequence;
                    yield EntryMetadata.fromIndex(row);
                }
                if (!this.#readPrevious()) return;
            }
        } finally { this.assertCurrent(); }
    }
    *chronologicalMetadata(firstId = null) {
        this.assertCurrent();
        try {
            const start = firstId === null ? 0 : this.metadata(firstId).sequence;
            if (firstId === null) while (this.#readPrevious()) {}
            for (const row of this.#db.prepare('SELECT selectors FROM entries WHERE sequence >= ? ORDER BY sequence').iterate(start))
                yield EntryMetadata.fromIndex(row);
        } finally { this.assertCurrent(); }
    }
    // A memory store hands out the entries it holds. This one read each from the journal on
    // every ask: a model request, a usage estimate and the session's statistics each read
    // the whole context back, 0.9 MB for 388 entries. An entry never changes, so the store
    // keeps the ones of the context it last gave and lets go of what a compaction or another
    // branch leaves out.
    *contextEntries(leafId = this.lastId) {
        const held = new Map();
        for (const meta of this.contextMetadata(leafId)) {
            const entry = this.#context.get(meta.id) ?? this.get(meta.id);
            held.set(meta.id, entry);
            yield entry;
        }
        this.#context = held;
    }
    *children(parentId) {
        this.assertCurrent();
        try {
            // A child follows its parent in the journal. Reading through that
            // parent indexes every possible child; roots require the full index.
            if (parentId === null) while (this.#readPrevious()) {}
            else this.metadata(parentId);
            for (const row of this.#children.iterate(parentId)) yield this.get(row.id);
        } finally { this.assertCurrent(); }
    }
    *settingsMetadata(leafId = this.lastId) {
        this.assertCurrent();
        let id = leafId;
        try {
            for (const {raw, offset} of this.#backwardLines()) {
                if (id === null) return;
                const entry = this.#decode(raw);
                this.validate(entry);
                if (entry.id !== id) continue;
                yield new EntryMetadata(entry, offset, offset, raw.length);
                id = entry.parentId;
            }
            if (id !== null) throw new Error('Invalid native settings ancestry');
        } finally { this.assertCurrent(); }
    }
    trackedInputMetadata(inputId) { return this.#find(this.#input, inputId); }
    *labels() {
        this.assertCurrent();
        try {
            while (this.#readPrevious()) {}
            for (const row of this.#labels.iterate()) {
                const label = EntryMetadata.fromIndex(row).liveLabel;
                if (label) yield label;
            }
        } finally { this.assertCurrent(); }
    }
    label(id) { return this.#find(this.#label, id)?.liveLabel; }
    assertCurrent() {
        this.assertUsable();
        if (revision(fstatSync(this.#fd, { bigint: true })) !== this.#revision ||
            revision(statSync(this.file, { bigint: true })) !== this.#revision)
            throw new Error('Native session revision changed; reopen validated history, never replay');
    }
    #decode(raw) {
        // UTF16 decoding alone can need twice the encoded bytes; use actual VM
        // available heap, not a limit on the lifetime size of the session.
        if (raw.length * Uint16Array.BYTES_PER_ELEMENT > getHeapStatistics().total_available_size)
            throw new Error('Native entry decode exceeds currently available VM heap');
        return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(raw));
    }
    get(id) {
        const meta = this.metadata(id);
        if (!meta) return undefined;
        this.assertCurrent();
        if (meta.length * Uint16Array.BYTES_PER_ELEMENT > getHeapStatistics().total_available_size)
            throw new Error('Native entry decode exceeds currently available VM heap');
        const data = Buffer.allocUnsafe(meta.length);
        let offset = 0;
        while (offset < data.length) {
            const n = readSync(this.#fd, data, offset, data.length - offset, meta.offset + offset);
            if (!n) throw new Error('Incomplete native entry');
            offset += n;
        }
        const entry = this.#decode(data);
        this.assertCurrent();
        return entry;
    }
    #index(entry, offset, length) {
        this.validate(entry);
        // Byte offsets supply ordering; no lifetime row counter is needed.
        const meta = new EntryMetadata(entry, offset, offset, length);
        const parent = entry.parentId === null ? undefined : EntryMetadata.fromIndex(this.#metadata.get(entry.parentId));
        if (parent && parent.sequence >= meta.sequence) throw new Error('Invalid native entry ancestry');
        this.#insert.run(meta.sequence, meta.id, meta.parentId, meta.type, offset, length, meta.inputId, JSON.stringify(meta));
        this.observeEntry(entry, meta);
        return meta;
    }
    #readHeader() {
        const buffer = Buffer.allocUnsafe(4096), parts = [];
        let size = 0;
        for (let position = 0; position < this.#extent;) {
            const count = readSync(this.#fd, buffer, 0, Math.min(buffer.length, this.#extent - position), position);
            if (!count) throw new Error('Incomplete native header');
            const newline = buffer.subarray(0, count).indexOf(10);
            const part = Buffer.from(buffer.subarray(0, newline < 0 ? count : newline));
            parts.push(part); size += part.length;
            if (size * Uint16Array.BYTES_PER_ELEMENT > getHeapStatistics().total_available_size)
                throw new Error('Native header exceeds currently available VM heap');
            if (newline >= 0) {
                this.#header = EntryStore.validateHeader(this.#decode(Buffer.concat(parts, size)));
                this.#headerEnd = position + newline + 1;
                return;
            }
            position += count;
        }
        throw new Error('Incomplete native session header newline');
    }
    *#backwardLines() {
        const buffer = Buffer.allocUnsafe(64 * 1024);
        const newline = Buffer.allocUnsafe(1);
        if (!this.#extent || readSync(this.#fd, newline, 0, 1, this.#extent - 1) !== 1 || newline[0] !== 10)
            throw new Error('Incomplete native session newline');
        let position = this.#extent - 1, parts = [], size = 0;
        while (position > this.#headerEnd) {
            const start = Math.max(this.#headerEnd, position - buffer.length);
            const count = position - start;
            if (readSync(this.#fd, buffer, 0, count, start) !== count)
                throw new Error('Native session truncated during backward read');
            let end = count;
            for (let i = count - 1; i >= 0; i--) if (buffer[i] === 10) {
                const part = buffer.subarray(i + 1, end);
                const raw = parts.length ? Buffer.concat([part, ...parts], part.length + size) : part;
                yield { raw, offset: start + i + 1 };
                end = i; parts = []; size = 0;
            }
            const part = Buffer.from(buffer.subarray(0, end));
            parts.unshift(part); size += part.length;
            if (size * Uint16Array.BYTES_PER_ELEMENT > getHeapStatistics().total_available_size)
                throw new Error('Native entry exceeds currently available VM heap');
            position = start;
        }
        if (size) yield {raw: Buffer.concat(parts, size), offset: this.#headerEnd};
    }
    #readPrevious() {
        try {
            const next = this.#lines.next();
            if (next.done) return undefined;
            const {raw, offset} = next.value;
            const meta = this.#index(this.#decode(raw), offset, raw.length);
            this.#last ??= meta.id;
            return meta;
        } catch (error) {
            this.invalidate(error);
            throw error;
        }
    }
    refresh() {
        const before = fstatSync(this.#fd, { bigint: true });
        if (revision(statSync(this.file, { bigint: true })) !== revision(before) ||
            Number(before.size) < this.#extent) throw new Error('Native session replaced or truncated');
        if (this.#revision && revision(before) === this.#revision) return;
        if (this.#revision) throw new Error('Unrecognized native revision; open a fresh store');
        this.#extent = Number(before.size);
        this.#revision = revision(before);
        this.#readHeader();
        this.#lines = this.#backwardLines();
        const latest = this.#readPrevious();
        if (latest) for (const meta of this.ancestors(latest.id)) {
            if (meta.type === 'compaction') break;
        }
        this.assertCurrent();
    }
    /** Extend only after SessionManager's existing writer fence appended these exact bytes. */
    append(entry) {
        this.validate(entry);
        const before = this.#extent;
        const current = fstatSync(this.#fd, { bigint: true });
        const encoded = Buffer.from(JSON.stringify(entry) + '\n');
        if (Number(current.size) !== before + encoded.length ||
            revision(statSync(this.file, { bigint: true })) !== revision(current))
            throw new Error('Native append extent changed');
        const saved = Buffer.allocUnsafe(encoded.length);
        if (readSync(this.#fd, saved, 0, saved.length, before) !== saved.length || !saved.equals(encoded))
            throw new Error('Native appended entry differs');
        if (entry.parentId !== null && !this.metadata(entry.parentId))
            throw new Error('Invalid native append ancestry');
        this.#last = this.#index(entry, before, encoded.length - 1).id;
        if (this.#entryCount !== undefined) this.#entryCount++;
        this.#extent = Number(current.size);
        this.#revision = revision(current);
    }
    committedAppend(entry) { this.append(entry); return this; }
    storedAt(file) {
        if (resolve(file) !== this.file) throw new Error('Native storage identity differs');
        this.assertCurrent(); return this;
    }
    // The journal only grows, so the entries inside the extent one sync covered are durable
    // for good. A request asked for a sync per input it held, 180 of them for one answer.
    syncedAt(file) {
        this.storedAt(file);
        this.#synced = this.#extent;
        return this;
    }
    // Asked of the file this store indexed: another writer's change refuses here, as the
    // sync it replaces refused.
    durable(meta) { this.assertCurrent(); return meta.offset + meta.length <= this.#synced; }
    close() {
        this.invalidate();
        this.#context.clear();
        this.#lines?.return();
        this.#lines = undefined;
        const database = this.#db, descriptor = this.#fd;
        this.#db = undefined; this.#fd = undefined;
        try { database?.close(); }
        finally { if (descriptor !== undefined) closeSync(descriptor); }
    }
}
