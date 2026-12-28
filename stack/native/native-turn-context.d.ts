/** Read-only observations of the original SDK provider context. */
export interface NativeContextSegmentManifest {
    kind: string;
    provenance: readonly unknown[];
    sha256: string;
    utf8_bytes: number;
    tokens: number;
    contributors?: readonly NativeContextSegmentManifest[];
    captured_text?: readonly string[];
    source_spans?: readonly ContributionCoordinates[];
}
export interface ContributionCoordinates {
    kind: string;
    provenance: readonly unknown[];
    offset: number;
    length: number;
    sha256: string;
}
export interface InputContributionCoordinates extends ContributionCoordinates {
    images: readonly number[];
}
export declare class SystemLayerSegment {
    readonly value: string;
    readonly utf8Length: number;
    readonly sourceSpans: readonly ContributionCoordinates[];
    static unattributed(value: string): SystemLayerSegment;
    static join(segments: readonly SystemLayerSegment[], separator: string): SystemLayerSegment;
    trimmed(): SystemLayerSegment;
    static fromFile(path: string, raw: Uint8Array, content?: string): SystemLayerSegment;
    static fromResource(path: string, raw: Uint8Array, representation: string): SystemLayerSegment;
    append(content: string, provenance?: readonly unknown[]): void;
    extend(segment: SystemLayerSegment): void;
    replaced(content: string): SystemLayerSegment;
    sourceFile(): {kind: 'file'; path: string; sha256: string} | undefined;
}
export interface OwnerToolConnection {
    request(payload: Record<string, unknown>, maxRequest: number,
            maxResponse: number): Promise<{ok?: boolean; error?: string}>;
    execute(callId: string, name: string, args: Record<string, unknown>, signal?: AbortSignal): Promise<Record<string, unknown>>;
}
export interface OwnerToolEndpoint { path: string; token: string; }
export declare class AllowedTools {
    static capture(value?: readonly string[]): {allow(session: {allowTools(names: readonly string[], includeMcp?: boolean): void}, includeMcp?: boolean): void};
}
export declare class NativeInputClaim {
    readonly digest: string;
    readonly ownerTools: OwnerToolConnection;
    requireOwnerTools(value?: OwnerToolEndpoint): void;
    private readonly contributions;
    static capture(digest: string, request: {text: string; images?: readonly unknown[] | null}, contributions?: readonly InputContributionCoordinates[], ownerTools?: OwnerToolEndpoint): NativeInputClaim;
    observe(message: unknown, native: unknown, journal: unknown): NativeContextSegmentManifest[];
}
export interface NativeContextManifest {
    counter: string;
    offered_tools: {kind: 'reported_tools'; version: string; names: readonly string[]};
    segments: readonly NativeContextSegmentManifest[];
    requestId?: string;
}
/** A manifest as its process sends it: each segment less the leading entries the process sent
 * at that position before, named by their mark, and the values it has not sent before. */
export interface NativeContextObservation extends Omit<NativeContextManifest, 'segments'> {
    segments: readonly {manifest: NativeContextSegmentManifest; after?: string}[];
    values: NativeContextData['segments'];
}
export declare class PublishedContext {}
export interface NativeContextData {
    identity: {sessionId: string; sessionFile: string};
    counter: string;
    segments: readonly (NativeContextSegmentManifest &
        ({content: string} | {messages: readonly unknown[]} | {tools: readonly unknown[]}))[];
}
