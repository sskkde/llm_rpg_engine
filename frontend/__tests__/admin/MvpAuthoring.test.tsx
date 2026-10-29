import {fireEvent, screen, waitFor} from '@testing-library/react';
import type {ReactNode} from 'react';
import {renderWithIntl} from '@/test-utils';
import {MvpDraftEditor} from '@/components/admin/MvpDraftEditor';
import {
  createMvpDraft,
  getMvpStoryPackageVersion,
  instantiateMvpDraftVersion,
  listMvpDrafts,
  publishMvpDraft,
  updateMvpDraft,
  validateMvpDraft,
  type MvpContentDraft,
  type MvpDraftUpdateRequest,
} from '@/lib/api/mvpAuthoring';

jest.mock('@/i18n/navigation', () => ({
  Link: ({href, children, className}: {href: string; children: ReactNode; className?: string}) => <a href={href} className={className}>{children}</a>,
}));

jest.mock('@/lib/api/mvpAuthoring', () => ({
  createMvpDraft: jest.fn(),
  describeMvpAuthoringError: jest.fn((error: unknown) => error as {status?: number; code?: string; message: string}),
  getMvpDraft: jest.fn(),
  getMvpStoryPackageVersion: jest.fn(),
  instantiateMvpDraftVersion: jest.fn(),
  listMvpDrafts: jest.fn(),
  publishMvpDraft: jest.fn(),
  updateMvpDraft: jest.fn(),
  validateMvpDraft: jest.fn(),
}));

function starterDocument() {
  return {
    'pack.yaml': {schema_version: 3, id: 'mvp_test_story', name: '测试故事', version: '0.1.0'},
    'world.yaml': {world: {id: 'world_mvp_test_story', name: '测试世界', description: '', start_hour: 8, start_tick: 0}},
    'locations.yaml': {locations: [{id: 'start', name: '起点', description: ''}], routes: []},
    'characters.yaml': {characters: []},
    'initial_state.yaml': {initial_state: {player: {location_id: 'start', alive: true}, characters: [], flags: {}}},
    'rules.yaml': {rules: []},
    'lore.yaml': {lore: []},
    'interactions.yaml': {interactions: []},
    'beliefs.yaml': {initial_beliefs: []},
    'outcomes.yaml': {outcomes: [{id: 'success', status: 'succeeded', reason_code: 'done', description: ''}]},
  };
}

function makeDraft(overrides: Partial<MvpContentDraft> = {}): MvpContentDraft {
  return {
    id: 'draft-1',
    title: '新故事草稿',
    document: starterDocument(),
    revision: 1,
    author_id: 'admin-1',
    source_version_id: null,
    last_published_version_id: null,
    ...overrides,
  };
}

describe('MvpDraftEditor', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (listMvpDrafts as jest.Mock).mockResolvedValue([]);
    (createMvpDraft as jest.Mock).mockResolvedValue(makeDraft());
    (updateMvpDraft as jest.Mock).mockImplementation(async (_id: string, request: MvpDraftUpdateRequest) => makeDraft({
      title: request.title,
      document: request.document,
      revision: request.expected_revision + 1,
    }));
    (validateMvpDraft as jest.Mock).mockResolvedValue({is_valid: true, issues: [], package_id: 'mvp_test_story', pack_version: '0.1.0'});
    (publishMvpDraft as jest.Mock).mockResolvedValue({
      draft_id: 'draft-1', revision: 3, version_id: 'version-1', world_id: 'world-1',
      runtime_hash: 'runtime-hash', source_hash: 'source-hash', created: true,
    });
    (getMvpStoryPackageVersion as jest.Mock).mockResolvedValue({
      id: 'version-1', story_package_id: 'mvp_test_story', version: '0.1.0', status: 'published',
      world_id: 'world-1', manifest_json: {version: 1}, source_hash: 'source-hash',
    });
    (instantiateMvpDraftVersion as jest.Mock).mockResolvedValue({
      playthrough_instance_id: 'playthrough-1', session_id: 'session-1', version_id: 'version-1',
    });
  });

  it('creates, edits, saves, validates, publishes a read-only version, and links to a trial', async () => {
    renderWithIntl(<MvpDraftEditor />, {locale: 'zh'});
    await screen.findByRole('button', {name: '新建数据库草稿'});
    fireEvent.click(screen.getByRole('button', {name: '新建数据库草稿'}));

    await screen.findByText('草稿内容');
    fireEvent.change(screen.getByLabelText('草稿标题'), {target: {value: '可玩新故事'}});
    fireEvent.change(screen.getByLabelText('地点 1 名称'), {target: {value: '山门'}});
    fireEvent.click(screen.getByRole('button', {name: '添加路线'}));
    fireEvent.change(screen.getByLabelText('路线 1 耗时'), {target: {value: '3'}});
    fireEvent.click(screen.getByRole('button', {name: '添加 NPC'}));
    fireEvent.change(screen.getByLabelText('NPC 1 名称'), {target: {value: '静璃师姐'}});
    fireEvent.change(screen.getByLabelText('规则 JSON'), {target: {value: '[]'}});

    fireEvent.click(screen.getByRole('button', {name: '保存草稿'}));
    await waitFor(() => {
      expect(updateMvpDraft).toHaveBeenCalledWith('draft-1', expect.objectContaining({
        title: '可玩新故事', expected_revision: 1,
      }));
    });
    expect((updateMvpDraft as jest.Mock).mock.calls[0][1].document['locations.yaml'].locations[0].name).toBe('山门');
    expect((updateMvpDraft as jest.Mock).mock.calls[0][1].document['characters.yaml'].characters[0].name).toBe('静璃师姐');

    fireEvent.click(screen.getByRole('button', {name: '保存并校验'}));
    await screen.findByText('校验通过');

    fireEvent.click(screen.getByRole('button', {name: '发布不可变版本'}));
    await screen.findByText('已发布版本（只读）');
    await screen.findByText('version-1');
    expect(publishMvpDraft).toHaveBeenCalledWith('draft-1', 2);

    await waitFor(() => expect(screen.getByRole('button', {name: '创建试玩链接'})).toBeEnabled());
    fireEvent.click(screen.getByRole('button', {name: '创建试玩链接'}));
    const trialLink = await screen.findByRole('link', {name: '进入试玩会话'});
    expect(trialLink).toHaveAttribute('href', '/game/session-1');
    expect(instantiateMvpDraftVersion).toHaveBeenCalledWith('mvp_test_story', 'version-1');
  });

  it('keeps local edits and offers an explicit reload when a save conflicts', async () => {
    (updateMvpDraft as jest.Mock).mockRejectedValue({status: 409, detail: {code: 'DRAFT_REVISION_CONFLICT'}});
    renderWithIntl(<MvpDraftEditor />, {locale: 'zh'});
    await screen.findByRole('button', {name: '新建数据库草稿'});
    fireEvent.click(screen.getByRole('button', {name: '新建数据库草稿'}));
    await screen.findByText('草稿内容');
    fireEvent.change(screen.getByLabelText('草稿标题'), {target: {value: '本地新标题'}});
    fireEvent.click(screen.getByRole('button', {name: '保存草稿'}));

    expect(await screen.findByText(/保存冲突：服务器上的草稿修订已变化/)).toBeInTheDocument();
    expect(screen.getByDisplayValue('本地新标题')).toBeInTheDocument();
    expect(screen.getByRole('button', {name: /重新载入服务器版本/})).toBeInTheDocument();
  });

  it('applies full-document JSON to the editor and preserves non-form sections on save', async () => {
    const importedDocument = {
      ...starterDocument(),
      'items.yaml': {items: [{id: 'trial_token', name: '试炼令牌'}]},
      'lore.yaml': {lore: [{id: 'lore_token', name: '令牌线索', text: '石碑刻着一行字。'}]},
      'interactions.yaml': {interactions: [{id: 'inspect_stele', location_id: 'start', action: 'observe'}]},
      'beliefs.yaml': {initial_beliefs: [{npc_id: 'senior_sister', claim_ref: 'formation_safe', value: true}]},
      'outcomes.yaml': {outcomes: [{id: 'win', status: 'succeeded', reason_code: 'goal', description: '完成试炼。'}]},
    };
    renderWithIntl(<MvpDraftEditor />, {locale: 'zh'});
    await screen.findByRole('button', {name: '新建数据库草稿'});
    fireEvent.click(screen.getByRole('button', {name: '新建数据库草稿'}));
    await screen.findByText('草稿内容');

    const fullDocumentEditor = screen.getByLabelText('完整文档 JSON');
    fireEvent.change(fullDocumentEditor, {target: {value: JSON.stringify(importedDocument, null, 2)}});
    fireEvent.click(screen.getByRole('button', {name: '应用完整文档 JSON'}));
    expect(screen.getByLabelText('内容包 ID')).toHaveValue('mvp_test_story');
    fireEvent.click(screen.getByRole('button', {name: '保存草稿'}));

    await waitFor(() => expect(updateMvpDraft).toHaveBeenCalled());
    const request = (updateMvpDraft as jest.Mock).mock.calls[0][1] as MvpDraftUpdateRequest;
    expect(request.document['items.yaml']).toEqual(importedDocument['items.yaml']);
    expect(request.document['lore.yaml']).toEqual(importedDocument['lore.yaml']);
    expect(request.document['interactions.yaml']).toEqual(importedDocument['interactions.yaml']);
    expect(request.document['beliefs.yaml']).toEqual(importedDocument['beliefs.yaml']);
    expect(request.document['outcomes.yaml']).toEqual(importedDocument['outcomes.yaml']);
  });

  it('keeps invalid full-document JSON in the browser without sending a save', async () => {
    renderWithIntl(<MvpDraftEditor />, {locale: 'zh'});
    await screen.findByRole('button', {name: '新建数据库草稿'});
    fireEvent.click(screen.getByRole('button', {name: '新建数据库草稿'}));
    await screen.findByText('草稿内容');

    const fullDocumentEditor = screen.getByLabelText('完整文档 JSON');
    fireEvent.change(fullDocumentEditor, {target: {value: '{invalid json'}});
    fireEvent.click(screen.getByRole('button', {name: '应用完整文档 JSON'}));
    expect(screen.getAllByText(/完整文档 JSON 格式错误/).length).toBeGreaterThan(0);
    expect(fullDocumentEditor).toHaveValue('{invalid json');

    fireEvent.click(screen.getByRole('button', {name: '保存草稿'}));
    expect(updateMvpDraft).not.toHaveBeenCalled();
    expect(fullDocumentEditor).toHaveValue('{invalid json');
  });
});
