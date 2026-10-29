import {apiRequest} from '@/lib/api';

export type MvpDraftDocument = Record<string, unknown>;

export interface MvpContentDraft {
  id: string;
  title: string;
  document: MvpDraftDocument;
  revision: number;
  author_id?: string | null;
  source_version_id?: string | null;
  last_published_version_id?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface MvpDraftCreateRequest {
  title: string;
  document: MvpDraftDocument;
  source_version_id?: string;
}

export interface MvpDraftUpdateRequest {
  document: MvpDraftDocument;
  expected_revision: number;
  title?: string;
}

export interface MvpDraftValidationIssue {
  severity?: string;
  message: string;
  path?: string;
  code?: string;
}

export interface MvpDraftDiagnostics {
  is_valid: boolean;
  issues: MvpDraftValidationIssue[];
  package_id?: string | null;
  pack_version?: string | null;
  source_hash?: string | null;
  runtime_hash?: string | null;
  bundle_schema_version?: number | null;
  engine_rules_version?: number | null;
  counts?: Record<string, number>;
}

export interface MvpDraftPublishResponse {
  draft_id: string;
  revision: number;
  version_id: string;
  world_id: string;
  runtime_hash: string;
  source_hash: string;
  created: boolean;
}

export interface MvpStoryPackageVersion {
  id: string;
  story_package_id: string;
  version: string;
  status: string;
  world_id?: string | null;
  manifest_json: Record<string, unknown>;
  source_hash?: string | null;
  published_at?: string | null;
}

export interface MvpPlaythroughResponse {
  playthrough_instance_id: string;
  session_id: string;
  version_id?: string;
}

export interface MvpAuthoringError {
  status?: number;
  code?: string;
  message: string;
}

export async function listMvpDrafts(limit = 100): Promise<MvpContentDraft[]> {
  return apiRequest<MvpContentDraft[]>(`/admin/content-drafts?limit=${limit}`);
}

export async function getMvpDraft(draftId: string): Promise<MvpContentDraft> {
  return apiRequest<MvpContentDraft>(`/admin/content-drafts/${encodeURIComponent(draftId)}`);
}

export async function createMvpDraft(request: MvpDraftCreateRequest): Promise<MvpContentDraft> {
  return apiRequest<MvpContentDraft>('/admin/content-drafts', {
    method: 'POST',
    body: JSON.stringify(request),
  });
}

export async function updateMvpDraft(
  draftId: string,
  request: MvpDraftUpdateRequest,
): Promise<MvpContentDraft> {
  return apiRequest<MvpContentDraft>(`/admin/content-drafts/${encodeURIComponent(draftId)}`, {
    method: 'PUT',
    body: JSON.stringify(request),
  });
}

export async function validateMvpDraft(draftId: string): Promise<MvpDraftDiagnostics> {
  return apiRequest<MvpDraftDiagnostics>(`/admin/content-drafts/${encodeURIComponent(draftId)}/validate`, {
    method: 'POST',
  });
}

export async function publishMvpDraft(
  draftId: string,
  expectedRevision: number,
): Promise<MvpDraftPublishResponse> {
  return apiRequest<MvpDraftPublishResponse>(`/admin/content-drafts/${encodeURIComponent(draftId)}/publish`, {
    method: 'POST',
    body: JSON.stringify({expected_revision: expectedRevision}),
  });
}

export async function getMvpStoryPackageVersion(versionId: string): Promise<MvpStoryPackageVersion> {
  return apiRequest<MvpStoryPackageVersion>(`/admin/story-package-versions/${encodeURIComponent(versionId)}`);
}

export async function instantiateMvpDraftVersion(
  storyPackageId: string,
  versionId: string,
): Promise<MvpPlaythroughResponse> {
  return apiRequest<MvpPlaythroughResponse>('/sessions/instantiate', {
    method: 'POST',
    body: JSON.stringify({
      story_package_id: storyPackageId,
      version_id: versionId,
      runtime_mode: 'content_v1',
    }),
  });
}

export function describeMvpAuthoringError(error: unknown): MvpAuthoringError {
  const candidate = (error ?? {}) as {status?: unknown; detail?: unknown; message?: unknown};
  const status = typeof candidate.status === 'number' ? candidate.status : undefined;
  const detail = candidate.detail;
  const detailObject = typeof detail === 'object' && detail !== null
    ? detail as {code?: unknown; message?: unknown}
    : undefined;
  const code = typeof detailObject?.code === 'string' ? detailObject.code : undefined;
  const message = typeof detail === 'string'
    ? detail
    : typeof detailObject?.message === 'string'
      ? detailObject.message
      : typeof candidate.message === 'string'
        ? candidate.message
        : '请求失败，请稍后重试。';
  return {status, code, message};
}
