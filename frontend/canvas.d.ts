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
  surroundings?: Readonly<{ before: string; after: string }>; // Displayed context only. Never a write grant.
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
export type ApprovalPolicy = 'outside' | 'always' | 'never';
export type ReadOnlyReference = Readonly<{ documentId: string; version: number }>;
export type Request = Readonly<{
  jobId: string;
  ref: DocumentRef;
  location: Location | null;
  context: Context; // Primary selection, viewport, full document or answer excerpt.
  references: readonly ReadOnlyReference[]; // Explicit, one request only. Never write targets.
  instruction: string;
}> & (
  | { readonly mode: 'action'; readonly target: Target | null }
  | { readonly mode: 'question'; readonly target: null }
  | { readonly mode: 'revise'; readonly target: Target }
  | { readonly mode: 'replace'; readonly target: RangeTarget; readonly replacement: Content }
);

/**
 * Host-side domain contract. Python implements the operations via /action and /updates.
 * One shared timeline, one primary document per job. The host owns all coordinates.
 * A frozen preview may move through verified, disjoint edits only.
 */
export type Preview = Readonly<{
  proposalId: string;
  base: DocumentRef;
  scope: 'selection' | 'nearby' | 'document';
  changes: readonly Readonly<{ location: Location; before: Content; after: Content }>[];
  warnings: readonly string[];
  requiresConfirmation: boolean;
}>;
export type Receipt = Readonly<{
  ref: DocumentRef;
  destination: 'source' | 'reflowed-pdf';
  backupVersion: number;
}>;
export type JobEvent = Readonly<{ jobId: string; ref: DocumentRef }> & (
  | { readonly status: 'queued' | 'running' }
  | { readonly status: 'answered'; readonly answer: Content }
  | { readonly status: 'preview'; readonly preview: Preview }
  | { readonly status: 'committed'; readonly receipt: Receipt }
  | { readonly status: 'failed'; readonly reason: string }
);
export interface DocumentSession {
  readonly views: readonly string[];
  readonly ref: DocumentRef;
  readonly dirty: boolean;
  saveSource(base: DocumentRef, text: string): Promise<Receipt>;
  restore(base: DocumentRef, version: number): Promise<Receipt>;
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
  readonly policy: ApprovalPolicy;
  setPolicy(policy: ApprovalPolicy): Promise<void>;
  open(): Promise<readonly DocumentSession[]>;
  close(ref: DocumentRef, opened: number): Promise<void>; // Release this open handle, keep its history.
  submit(request: Request): Promise<void>; // Returns on acceptance, ahead of model completion.
  subscribe(listener: (event: JobEvent) => void): () => void;
  confirm(proposalId: string): Promise<Receipt>; // Persists on acceptance.
  discard(proposalId: string): Promise<void>;
  mount(session: DocumentSession, viewId: string): Promise<{
    canvas: Canvas;
    dispose(): void;
  }>;
}

/** File canvases use Unicode code points with an exclusive end, in saved source. */
export type Bounds = Readonly<{start: number; end: number}>;
export type TextRange = RangeTarget & Readonly<{anchor: Bounds; opened: number}>;
export type MarkKind = 'highlight' | 'underline' | 'strike' | 'note';
export type MarkColor = 'yellow' | 'green' | 'blue' | 'pink' | 'purple' | 'orange';
export type BatchResult = Readonly<{count: number; added: number}>;
export type MarkStyle = Readonly<{kind: MarkKind; color: MarkColor; note: string}>;
export type Annotation = Bounds & MarkStyle & Readonly<{
  id: string; quote: string; orphaned: boolean;
}>;
export interface FileCanvas extends Canvas {
  /** Locating a mark only needs visual coordinates. Masking also needs a verified text range. */
  canDisplay(bounds: Bounds, purpose?: 'locate' | 'mask'): boolean | Promise<boolean>;
  decorate(items: readonly Annotation[], hidden: readonly Bounds[], focus: Bounds | null): void;
}
/** Bound to a mount. A resolved edit means accepted for processing, possibly pending review. */
export interface CanvasActions {
  readonly ref: DocumentRef;
  range(start: number, end: number): TextRange;
  getSelection(): TextRange | null;
  getLocation(): Location | null;
  read: Canvas['read'];
  find(query: string): TextRange[];
  makeVisible(target: string | TextRange | Location): Promise<void>;
  hide(range: TextRange): Promise<void>;
  show(range: TextRange): void;
  showAll(): void;
  revealNext(): void;
  clearFocus(): void;
  hiddenRanges(): TextRange[];
  listAnnotations(): Annotation[];
  /** Literal, case-sensitive matching, as in find(). One atomic sidecar commit. */
  markAll(query: string, kind: MarkKind, color?: MarkColor, note?: string): Promise<BatchResult>;
  highlightAll(query: string, color?: MarkColor, note?: string): Promise<BatchResult>;
  highlight(range: TextRange, color?: MarkColor, note?: string): Promise<void>;
  underline(range: TextRange, color?: MarkColor, note?: string): Promise<void>;
  strikeThrough(range: TextRange, color?: MarkColor, note?: string): Promise<void>;
  annotate(range: TextRange, note: string, color?: MarkColor): Promise<void>;
  updateAnnotation(id: string, patch: Partial<MarkStyle>, revision?: string): Promise<void>;
  removeAnnotation(id: string, revision?: string): Promise<void>;
  replace(range: TextRange | 'document', text: string): Promise<void>;
  insertBefore(range: TextRange, text: string): Promise<void>;
  insertAfter(range: TextRange, text: string): Promise<void>;
  delete(range: TextRange): Promise<void>;
  move(range: TextRange, destination: number): Promise<void>;
  replaceAll(query: string, text: string): Promise<void>;
}
declare global {
  interface Window { readonly canvasActions: CanvasActions | null }
}
