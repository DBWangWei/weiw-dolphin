/**
 * Canvas v1. JSON values only across the view/host boundary. No DOM nodes,
 * filenames, file handles, SQL versions inferred from UI serials or CLI tokens.
 */
export type Json = null | boolean | string | number | readonly Json[] | { readonly [key: string]: Json };
export type Format = 'text' | 'markdown';
export type Content = Readonly<{ format: Format; text: string }>;
export type DocumentRef = Readonly<{ documentId: string; adapter: string; version: number }>;
export type Location = Readonly<{
  ref: DocumentRef;
  anchor: Exclude<Json, null>; // Only this adapter interprets the value.
  label: string;
}>;
export type RangeTarget = Readonly<{ kind: 'range'; ref: DocumentRef; anchor: Exclude<Json, null> }>;
export type DocumentTarget = Readonly<{ kind: 'document'; ref: DocumentRef }>;
export type Target = RangeTarget | DocumentTarget;
export type Selection = Content & Readonly<{
  ref: DocumentRef;
  location: Location;
  range: RangeTarget | null; // Text can be quotable without an exact source mapping.
}>;
export type Projection = Content & Readonly<{
  ref: DocumentRef;
  scope: 'visible' | 'document';
  granularity: 'exact' | 'block' | 'page';
}>;
export type Capabilities = Readonly<{
  formats: readonly Format[];
  targets: readonly Target['kind'][];
  saveModes: readonly ('save' | 'saveAs' | 'export')[];
}>;

/** One mounted view. Selection and location must be capturable before focus changes. */
export interface Canvas {
  readonly ref: DocumentRef;
  readonly capabilities: Capabilities;
  getSelection(): Selection | null;
  onSelectionChange(listener: () => void): () => void;
  read(scope: Projection['scope'], format: Format, signal?: AbortSignal): Promise<Projection>;
  getLocation(): Location | null;
  reveal(location: Location, options?: { flash?: boolean }): boolean | Promise<boolean>;
}

/** An answer excerpt is context. Only its original document range can be replaced. */
export type AnswerQuote = Readonly<{
  ref: DocumentRef;
  answerId: string;
  excerpt: Content;
  origin: RangeTarget | null;
}>;
export type Context = Selection | Projection | AnswerQuote;
export type Request = Readonly<{
  jobId: string;
  ref: DocumentRef;
  location: Location | null;
  context: readonly Context[];
  instruction: string;
}> & (
  | { readonly mode: 'question'; readonly target: null }
  | { readonly mode: 'revise'; readonly target: Target }
  | { readonly mode: 'replace'; readonly target: RangeTarget; readonly replacement: Content }
);

/**
 * Host-side contract for future format adapters. A job is bound to one document.
 * prepare resolves the stored job and plans the actual changes without writing.
 * commit refers to a frozen preview. The model has no access to this interface.
 */
export type Preview = Readonly<{
  proposalId: string;
  base: DocumentRef;
  changes: readonly Readonly<{ location: Location; before: Content; after: Content }>[];
  warnings: readonly string[];
  requiresConfirmation: boolean;
}>;
export type Receipt = Readonly<{ ref: DocumentRef; dirty: boolean }>;
export type JobEvent = Readonly<{ jobId: string; ref: DocumentRef }> & (
  | { readonly status: 'queued' | 'running' | 'cancelled' }
  | { readonly status: 'answered'; readonly answer: Content }
  | { readonly status: 'preview'; readonly preview: Preview }
  | { readonly status: 'committed'; readonly receipt: Receipt }
  | { readonly status: 'failed'; readonly reason: string }
);
export interface DocumentSession {
  readonly views: readonly string[];
  readonly ref: DocumentRef;
  readonly dirty: boolean;
  submit(request: Request): Promise<void>; // Resolves on acceptance, not model completion.
  subscribe(listener: (event: JobEvent) => void): () => void;
  cancel(jobId: string): Promise<void>;
  prepare(jobId: string, replacement: Content): Promise<Preview>;
  commit(proposalId: string, decision: 'automatic' | 'confirmed'): Promise<Receipt>;
  discard(proposalId: string): Promise<void>;
  save(ref: DocumentRef, mode: Capabilities['saveModes'][number]): Promise<Receipt>;
}

/** Host-local wrapper. Native snapshot/patch/byte details never travel to the model. */
export interface FormatAdapter<Snapshot, Patch> {
  decode(bytes: Uint8Array): Promise<Snapshot>;
  plan(base: Snapshot, target: Target, replacement: Content): Promise<{
    patch: Patch;
    changes: Preview['changes'];
    warnings: Preview['warnings'];
  }>;
  apply(base: Snapshot, patch: Patch): Promise<Snapshot>;
  encode(snapshot: Snapshot): Promise<Uint8Array>;
}

/** Local UI only. The user chooses a file. Changing views preserves the session. */
export interface Workspace {
  open(): Promise<DocumentSession | null>;
  mount(session: DocumentSession, viewId: string): Promise<{
    canvas: Canvas;
    dispose(): void;
  }>;
}
