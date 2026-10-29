'use client';

import {useCallback, useEffect, useState} from 'react';
import {Link} from '@/i18n/navigation';
import {Button} from '@/components/ui/Button';
import {
  createMvpDraft,
  describeMvpAuthoringError,
  getMvpDraft,
  getMvpStoryPackageVersion,
  instantiateMvpDraftVersion,
  listMvpDrafts,
  publishMvpDraft,
  updateMvpDraft,
  validateMvpDraft,
  type MvpContentDraft,
  type MvpDraftDiagnostics,
  type MvpDraftDocument,
  type MvpStoryPackageVersion,
} from '@/lib/api/mvpAuthoring';

type JsonObject = Record<string, unknown>;
type LocationDraft = JsonObject & {id: string; name: string; description: string};
type RouteDraft = JsonObject & {from: string; to: string; travel_ticks: number; bidirectional: boolean};
type CharacterDraft = JsonObject & {
  id: string;
  name: string;
  description: string;
  initial_location_id: string;
  alive: boolean;
};

const MAX_FULL_DOCUMENT_BYTES = 1024 * 1024;

function isJsonObject(value: unknown): value is JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isJsonObjectArray(value: unknown): value is JsonObject[] {
  return Array.isArray(value) && value.every(isJsonObject);
}

function utf8ByteLength(value: string): number {
  let byteLength = 0;
  for (const character of value) {
    const codePoint = character.codePointAt(0) ?? 0;
    byteLength += codePoint <= 0x7f ? 1 : codePoint <= 0x7ff ? 2 : codePoint <= 0xffff ? 3 : 4;
  }
  return byteLength;
}

function asObject(value: unknown): JsonObject {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? value as JsonObject
    : {};
}

function asArray<T extends JsonObject>(value: unknown): T[] {
  return Array.isArray(value) ? value.filter((item): item is T => typeof item === 'object' && item !== null && !Array.isArray(item)) : [];
}

function asText(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function asNumber(value: unknown, fallback = 1): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

function starterDocument(): MvpDraftDocument {
  const suffix = `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
  const packageId = `new_story_${suffix}`;
  return {
    'pack.yaml': {schema_version: 3, id: packageId, name: '新故事', version: '0.1.0'},
    'world.yaml': {world: {id: `world_${suffix}`, name: '新世界', description: '', start_hour: 8, start_tick: 0}},
    'locations.yaml': {
      locations: [
        {id: 'gate', name: '山门', description: '', tags: ['start']},
        {id: 'plaza', name: '广场', description: '', tags: []},
      ],
      routes: [{from: 'gate', to: 'plaza', travel_ticks: 2, bidirectional: true}],
    },
    'characters.yaml': {characters: []},
    'initial_state.yaml': {
      initial_state: {player: {location_id: 'gate', alive: true}, characters: [], flags: {opened: false}},
    },
    'rules.yaml': {
      rules: [{
        id: 'open_route',
        trigger: {type: 'on_time_crossed', due_tick: 3, phase: 'environment'},
        effects: [{type: 'flag_set', key: 'opened', value: true}],
        fire_policy: {mode: 'once_per_instance'},
      }],
    },
    'lore.yaml': {lore: [{id: 'hint', name: '线索', text: '石碑微微发亮。', tags: []}]},
    'interactions.yaml': {
      interactions: [{
        id: 'stele', location_id: 'plaza', name: '石碑', description: '', action: 'observe',
        duration_minutes: 1, reveals: ['hint'],
      }],
    },
    'beliefs.yaml': {initial_beliefs: []},
    'outcomes.yaml': {outcomes: [{id: 'win', status: 'succeeded', reason_code: 'won', description: ''}]},
  };
}

export function MvpDraftEditor() {
  const [drafts, setDrafts] = useState<MvpContentDraft[]>([]);
  const [activeDraft, setActiveDraft] = useState<MvpContentDraft | null>(null);
  const [baseDocument, setBaseDocument] = useState<MvpDraftDocument>({});
  const [draftTitle, setDraftTitle] = useState('');
  const [packageId, setPackageId] = useState('');
  const [packageName, setPackageName] = useState('');
  const [packageVersion, setPackageVersion] = useState('0.1.0');
  const [worldName, setWorldName] = useState('');
  const [locations, setLocations] = useState<LocationDraft[]>([]);
  const [routes, setRoutes] = useState<RouteDraft[]>([]);
  const [characters, setCharacters] = useState<CharacterDraft[]>([]);
  const [rulesJson, setRulesJson] = useState('[]');
  const [fullDocumentJson, setFullDocumentJson] = useState('{}');
  const [fullDocumentJsonPending, setFullDocumentJsonPending] = useState(false);
  const [fullDocumentJsonError, setFullDocumentJsonError] = useState<string | null>(null);
  const fullDocumentJsonBytes = utf8ByteLength(fullDocumentJson);
  const [isDirty, setIsDirty] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [isValidating, setIsValidating] = useState(false);
  const [isPublishing, setIsPublishing] = useState(false);
  const [isStartingTrial, setIsStartingTrial] = useState(false);
  const [diagnostics, setDiagnostics] = useState<MvpDraftDiagnostics | null>(null);
  const [publishedVersion, setPublishedVersion] = useState<MvpStoryPackageVersion | null>(null);
  const [trialSessionId, setTrialSessionId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const activePublishedVersion = activeDraft?.last_published_version_id
    && publishedVersion?.id === activeDraft.last_published_version_id
    ? publishedVersion
    : null;

  const applyDraft = useCallback((draft: MvpContentDraft) => {
    const document = draft.document ?? {};
    const pack = asObject(document['pack.yaml']);
    const worldFile = asObject(document['world.yaml']);
    const world = asObject(worldFile.world);
    const locationFile = asObject(document['locations.yaml']);
    const characterFile = asObject(document['characters.yaml']);
    const rulesFile = asObject(document['rules.yaml']);
    const loadedLocations = asArray<LocationDraft>(locationFile.locations).map((item) => ({
      ...item,
      id: asText(item.id),
      name: asText(item.name),
      description: asText(item.description),
    }));
    const loadedCharacters = asArray<CharacterDraft>(characterFile.characters).map((item) => ({
      ...item,
      id: asText(item.id),
      name: asText(item.name),
      description: asText(item.description),
      initial_location_id: asText(item.initial_location_id),
      alive: typeof item.alive === 'boolean' ? item.alive : true,
    }));
    setActiveDraft(draft);
    setBaseDocument(document);
    setFullDocumentJson(JSON.stringify(document, null, 2));
    setFullDocumentJsonPending(false);
    setFullDocumentJsonError(null);
    setDraftTitle(draft.title);
    setPackageId(asText(pack.id));
    setPackageName(asText(pack.name));
    setPackageVersion(asText(pack.version, '0.1.0'));
    setWorldName(asText(world.name));
    setLocations(loadedLocations);
    setRoutes(asArray<RouteDraft>(locationFile.routes).map((item) => ({
      ...item,
      from: asText(item.from),
      to: asText(item.to),
      travel_ticks: asNumber(item.travel_ticks, 1),
      bidirectional: typeof item.bidirectional === 'boolean' ? item.bidirectional : true,
    })));
    setCharacters(loadedCharacters);
    setRulesJson(JSON.stringify(asArray<JsonObject>(rulesFile.rules), null, 2));
    setIsDirty(false);
    setDiagnostics(null);
    setTrialSessionId(null);
    setConflict(false);
    setError(null);
  }, []);

  const loadDraftList = useCallback(async (restoreFirst: boolean) => {
    setIsLoading(true);
    setError(null);
    try {
      const rows = await listMvpDrafts();
      setDrafts(rows);
      if (restoreFirst && rows.length > 0) {
        const restored = await getMvpDraft(rows[0].id);
        applyDraft(restored);
      }
    } catch (loadError) {
      setError(describeMvpAuthoringError(loadError).message || '草稿列表加载失败。');
    } finally {
      setIsLoading(false);
    }
  }, [applyDraft]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void loadDraftList(true);
  }, [loadDraftList]);

  useEffect(() => {
    const versionId = activeDraft?.last_published_version_id;
    if (!versionId) return;
    let cancelled = false;
    void getMvpStoryPackageVersion(versionId)
      .then((version) => {
        if (!cancelled) setPublishedVersion(version);
      })
      .catch(() => {
        if (!cancelled) setPublishedVersion(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeDraft?.last_published_version_id]);

  const markDirty = () => {
    setIsDirty(true);
    setDiagnostics(null);
    setConflict(false);
    setError(null);
  };

  const buildDocument = (): MvpDraftDocument => {
    if (!draftTitle.trim()) throw new Error('请填写草稿标题。');
    if (!packageId.trim() || !packageName.trim() || !packageVersion.trim()) {
      throw new Error('请填写内容包 ID、名称和版本号。');
    }
    if (locations.length === 0) throw new Error('至少需要一个地点。');
    let rules: unknown;
    try {
      rules = JSON.parse(rulesJson || '[]');
    } catch {
      throw new Error('规则 JSON 格式错误，请修正后再保存。');
    }
    if (!Array.isArray(rules)) throw new Error('规则 JSON 顶层必须是数组。');

    const locationFile = asObject(baseDocument['locations.yaml']);
    const characterFile = asObject(baseDocument['characters.yaml']);
    const packFile = asObject(baseDocument['pack.yaml']);
    const worldFile = asObject(baseDocument['world.yaml']);
    const world = asObject(worldFile.world);
    const initialFile = asObject(baseDocument['initial_state.yaml']);
    const initial = asObject(initialFile.initial_state);
    const player = asObject(initial.player);
    const oldInitialCharacters = asArray<JsonObject>(initial.characters);
    const oldById = new Map(oldInitialCharacters.map((item) => [asText(item.id), item]));
    const fallbackLocationId = locations[0]?.id || 'start';
    const playerLocationId = locations.some((item) => item.id === player.location_id)
      ? asText(player.location_id)
      : fallbackLocationId;

    return {
      ...baseDocument,
      'pack.yaml': {
        ...packFile,
        schema_version: typeof packFile.schema_version === 'number' ? packFile.schema_version : 3,
        id: packageId.trim(),
        name: packageName.trim(),
        version: packageVersion.trim(),
      },
      'world.yaml': {
        ...worldFile,
        world: {...world, name: worldName.trim()},
      },
      'locations.yaml': {
        ...locationFile,
        locations: locations.map((item) => ({...item, id: item.id.trim(), name: item.name.trim()})),
        routes: routes.map((item) => ({...item, from: item.from.trim(), to: item.to.trim()})),
      },
      'characters.yaml': {
        ...characterFile,
        characters: characters.map((item) => ({...item, id: item.id.trim(), name: item.name.trim()})),
      },
      'rules.yaml': {...asObject(baseDocument['rules.yaml']), rules},
      'initial_state.yaml': {
        ...initialFile,
        initial_state: {
          ...initial,
          player: {...player, location_id: playerLocationId},
          characters: characters.map((item) => ({
            ...oldById.get(item.id),
            id: item.id.trim(),
            location_id: item.initial_location_id || fallbackLocationId,
            alive: item.alive,
          })),
        },
      },
    };
  };

  const applyFullDocumentJson = () => {
    if (!activeDraft) return;
    const reject = (message: string) => {
      setFullDocumentJsonError(message);
      setError(message);
    };
    let parsed: unknown;
    try {
      parsed = JSON.parse(fullDocumentJson);
    } catch {
      reject('完整文档 JSON 格式错误；文本已保留在浏览器中，修正后再应用。');
      return;
    }
    if (!isJsonObject(parsed)) {
      reject('完整文档 JSON 顶层必须是对象。');
      return;
    }

    const locationFile = asObject(parsed['locations.yaml']);
    if (!isJsonObjectArray(locationFile.locations)) {
      reject('完整文档 JSON 的 locations.yaml.locations 必须是对象数组。');
      return;
    }
    if (locationFile.routes !== undefined && !isJsonObjectArray(locationFile.routes)) {
      reject('完整文档 JSON 的 locations.yaml.routes 必须是对象数组。');
      return;
    }
    const characterFile = parsed['characters.yaml'];
    if (characterFile !== undefined && !isJsonObjectArray(asObject(characterFile).characters)) {
      reject('完整文档 JSON 的 characters.yaml.characters 必须是对象数组。');
      return;
    }
    const rulesFile = parsed['rules.yaml'];
    if (rulesFile !== undefined && !isJsonObjectArray(asObject(rulesFile).rules)) {
      reject('完整文档 JSON 的 rules.yaml.rules 必须是对象数组。');
      return;
    }
    const initial = asObject(asObject(parsed['initial_state.yaml']).initial_state);
    if (initial.characters !== undefined && !isJsonObjectArray(initial.characters)) {
      reject('完整文档 JSON 的 initial_state.yaml.initial_state.characters 必须是对象数组。');
      return;
    }

    const compactJson = JSON.stringify(parsed);
    if (utf8ByteLength(compactJson) > MAX_FULL_DOCUMENT_BYTES) {
      reject('完整文档超过后端 1 MiB 限制；内容未应用或保存。');
      return;
    }
    const formattedJson = JSON.stringify(parsed, null, 2);
    applyDraft({...activeDraft, document: parsed});
    setFullDocumentJson(formattedJson);
    setFullDocumentJsonPending(false);
    setFullDocumentJsonError(null);
    markDirty();
  };

  const syncFullDocumentJsonFromForms = () => {
    if (fullDocumentJsonPending && !window.confirm('这会丢弃尚未应用的完整文档 JSON 文本，并从当前表单重新生成。是否继续？')) return;
    try {
      const document = buildDocument();
      const compactJson = JSON.stringify(document);
      if (utf8ByteLength(compactJson) > MAX_FULL_DOCUMENT_BYTES) {
        throw new Error('完整文档超过后端 1 MiB 限制，无法同步。');
      }
      setFullDocumentJson(JSON.stringify(document, null, 2));
      setFullDocumentJsonPending(false);
      setFullDocumentJsonError(null);
      setError(null);
    } catch (syncError) {
      const message = syncError instanceof Error ? syncError.message : '无法从表单生成完整文档 JSON。';
      setFullDocumentJsonError(message);
      setError(message);
    }
  };

  const handleCreateDraft = async () => {
    setError(null);
    setIsSaving(true);
    try {
      const created = await createMvpDraft({title: '新故事草稿', document: starterDocument()});
      setDrafts((current) => [created, ...current.filter((draft) => draft.id !== created.id)]);
      applyDraft(created);
    } catch (createError) {
      setError(describeMvpAuthoringError(createError).message);
    } finally {
      setIsSaving(false);
    }
  };

  const handleSelectDraft = async (draftId: string) => {
    if (isDirty && !window.confirm('当前草稿有未保存修改。切换将放弃这些修改，是否继续？')) return;
    setError(null);
    setIsLoading(true);
    try {
      const selected = await getMvpDraft(draftId);
      applyDraft(selected);
    } catch (loadError) {
      setError(describeMvpAuthoringError(loadError).message);
    } finally {
      setIsLoading(false);
    }
  };

  const handleReloadAfterConflict = async () => {
    if (!activeDraft) return;
    setIsLoading(true);
    try {
      const latest = await getMvpDraft(activeDraft.id);
      applyDraft(latest);
    } catch (loadError) {
      setError(describeMvpAuthoringError(loadError).message);
    } finally {
      setIsLoading(false);
    }
  };

  const saveCurrentDraft = async (): Promise<MvpContentDraft | null> => {
    if (fullDocumentJsonPending) {
      const message = '完整文档 JSON 有未应用修改；请先应用 JSON，或从表单同步 JSON 后再保存。';
      setFullDocumentJsonError(message);
      setError(message);
      return null;
    }
    if (!activeDraft) {
      setError('请先创建或选择一个数据库草稿。');
      return null;
    }
    setIsSaving(true);
    setError(null);
    try {
      const document = buildDocument();
      if (utf8ByteLength(JSON.stringify(document)) > MAX_FULL_DOCUMENT_BYTES) {
        const message = '完整文档超过后端 1 MiB 限制；内容未保存，请精简后重试。';
        setFullDocumentJsonError(message);
        setError(message);
        return null;
      }
      const saved = await updateMvpDraft(activeDraft.id, {
        title: draftTitle.trim(),
        document,
        expected_revision: activeDraft.revision,
      });
      setActiveDraft(saved);
      setBaseDocument(document);
      setFullDocumentJson(JSON.stringify(document, null, 2));
      setFullDocumentJsonPending(false);
      setFullDocumentJsonError(null);
      setDrafts((current) => current.map((draft) => draft.id === saved.id ? saved : draft));
      setIsDirty(false);
      setDiagnostics(null);
      setConflict(false);
      return saved;
    } catch (saveError) {
      const details = describeMvpAuthoringError(saveError);
      if (details.status === 409 || details.code === 'DRAFT_REVISION_CONFLICT') {
        setConflict(true);
        setError('保存冲突：服务器上的草稿修订已变化。本地内容未覆盖服务器版本；可继续复制本地内容，或选择“重新载入服务器版本”。');
      } else {
        setError(details.message);
      }
      return null;
    } finally {
      setIsSaving(false);
    }
  };

  const handleValidate = async () => {
    const saved = isDirty ? await saveCurrentDraft() : activeDraft;
    if (!saved) return;
    setIsValidating(true);
    setError(null);
    try {
      const result = await validateMvpDraft(saved.id);
      setDiagnostics(result);
      if (!result.is_valid) setError('校验未通过，请查看诊断并修正草稿。');
    } catch (validateError) {
      setError(describeMvpAuthoringError(validateError).message);
    } finally {
      setIsValidating(false);
    }
  };

  const handlePublish = async () => {
    const saved = isDirty ? await saveCurrentDraft() : activeDraft;
    if (!saved) return;
    setIsPublishing(true);
    setError(null);
    try {
      const result = await validateMvpDraft(saved.id);
      setDiagnostics(result);
      if (!result.is_valid) {
        setError('草稿校验未通过，不能发布。请先修正诊断项。');
        return;
      }
      const published = await publishMvpDraft(saved.id, saved.revision);
      const updatedDraft = {...saved, revision: published.revision, last_published_version_id: published.version_id};
      setActiveDraft(updatedDraft);
      setDrafts((current) => current.map((draft) => draft.id === updatedDraft.id ? updatedDraft : draft));
      setTrialSessionId(null);
    } catch (publishError) {
      const details = describeMvpAuthoringError(publishError);
      if (details.status === 409 || details.code === 'DRAFT_REVISION_CONFLICT') {
        setConflict(true);
        setError('发布冲突：草稿修订已变化，尚未发布。请重新载入最新草稿后重试。');
      } else {
        setError(details.message);
      }
    } finally {
      setIsPublishing(false);
    }
  };

  const handleStartTrial = async () => {
    const versionId = activePublishedVersion?.id;
    const storyPackageId = activePublishedVersion?.story_package_id;
    if (!versionId || !storyPackageId) {
      setError('已发布版本信息尚未加载完成，或当前环境尚无可试玩版本。');
      return;
    }
    setIsStartingTrial(true);
    setError(null);
    try {
      const playthrough = await instantiateMvpDraftVersion(storyPackageId, versionId);
      setTrialSessionId(playthrough.session_id);
    } catch (trialError) {
      setError(describeMvpAuthoringError(trialError).message);
    } finally {
      setIsStartingTrial(false);
    }
  };

  const updateLocation = (index: number, patch: Partial<LocationDraft>) => {
    setLocations((current) => current.map((location, locationIndex) => locationIndex === index
      ? {...location, ...patch}
      : location));
    markDirty();
  };

  const updateRoute = (index: number, patch: Partial<RouteDraft>) => {
    setRoutes((current) => current.map((route, routeIndex) => routeIndex === index
      ? {...route, ...patch}
      : route));
    markDirty();
  };

  const updateCharacter = (index: number, patch: Partial<CharacterDraft>) => {
    setCharacters((current) => current.map((character, characterIndex) => characterIndex === index
      ? {...character, ...patch}
      : character));
    markDirty();
  };

  const addLocation = () => {
    setLocations((current) => [...current, {id: `location_${current.length + 1}`, name: '', description: ''}]);
    markDirty();
  };

  const addRoute = () => {
    const firstId = locations[0]?.id ?? '';
    const secondId = locations[1]?.id ?? firstId;
    setRoutes((current) => [...current, {from: firstId, to: secondId, travel_ticks: 1, bidirectional: true}]);
    markDirty();
  };

  const addCharacter = () => {
    setCharacters((current) => [...current, {
      id: `npc_${current.length + 1}`,
      name: '',
      description: '',
      initial_location_id: locations[0]?.id ?? '',
      alive: true,
    }]);
    markDirty();
  };

  if (isLoading && !activeDraft && drafts.length === 0) {
    return <div role="status" className="rounded-lg border border-slate-200 bg-white p-6 text-slate-600">正在读取数据库草稿…</div>;
  }

  return (
    <section className="space-y-6" data-testid="mvp-draft-editor">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-2xl font-semibold text-slate-900 dark:text-slate-100">MVP 数据库草稿编辑器</h2>
          <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
            草稿按修订号保存；发布后生成不可变版本。后续修改请继续编辑草稿并发布新版本。
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => void handleCreateDraft()} disabled={isSaving || isValidating || isPublishing || isStartingTrial}>新建数据库草稿</Button>
          <Button variant="secondary" onClick={() => void loadDraftList(false)} disabled={isLoading || isSaving || isValidating || isPublishing || isStartingTrial}>刷新列表</Button>
        </div>
      </header>

      {error && (
        <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-red-800 dark:border-red-800 dark:bg-red-900/20 dark:text-red-200">
          <p>{error}</p>
          {conflict && activeDraft && (
            <Button variant="secondary" className="mt-3" onClick={() => void handleReloadAfterConflict()}>
              重新载入服务器版本（放弃本地编辑）
            </Button>
          )}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
        <aside className="rounded-lg border border-slate-200 bg-white p-4 dark:border-slate-700 dark:bg-slate-800">
          <h3 className="font-semibold text-slate-900 dark:text-slate-100">已保存草稿</h3>
          {drafts.length === 0 ? (
            <p className="mt-3 text-sm text-slate-500">暂无草稿。创建草稿后可在此恢复。</p>
          ) : (
            <ul className="mt-3 space-y-2">
              {drafts.map((draft) => (
                <li key={draft.id}>
                  <button
                    type="button"
                    onClick={() => void handleSelectDraft(draft.id)}
                    aria-current={activeDraft?.id === draft.id ? 'true' : undefined}
                    disabled={isLoading || isSaving || isValidating || isPublishing || isStartingTrial}
                    className={`w-full rounded-md border p-3 text-left disabled:opacity-50 ${activeDraft?.id === draft.id ? 'border-indigo-500 bg-indigo-50 dark:bg-indigo-900/20' : 'border-slate-200 dark:border-slate-600'}`}
                  >
                    <span className="block font-medium text-slate-900 dark:text-slate-100">{draft.title}</span>
                    <span className="block text-xs text-slate-500">修订 {draft.revision}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>

        <div className="min-w-0 space-y-5">
          {activeDraft ? (
            <>
              <fieldset disabled={isLoading || isSaving || isValidating || isPublishing} className="min-w-0 space-y-5 border-0 p-0">
              <section className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-800">
                <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-lg font-semibold">草稿内容</h3>
                  <span data-testid="draft-revision" className="text-sm text-slate-500">数据库修订：{activeDraft.revision}{isDirty ? '（有未保存修改）' : ''}</span>
                </div>
                <div className="grid gap-4 md:grid-cols-2">
                  <label className="block text-sm font-medium">草稿标题
                    <input aria-label="草稿标题" value={draftTitle} onChange={(event) => {setDraftTitle(event.target.value); markDirty();}} className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-900" />
                  </label>
                  <label className="block text-sm font-medium">内容包 ID
                    <input aria-label="内容包 ID" value={packageId} onChange={(event) => {setPackageId(event.target.value); markDirty();}} className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-900" />
                  </label>
                  <label className="block text-sm font-medium">内容包名称
                    <input aria-label="内容包名称" value={packageName} onChange={(event) => {setPackageName(event.target.value); markDirty();}} className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-900" />
                  </label>
                  <label className="block text-sm font-medium">内容包版本
                    <input aria-label="内容包版本" value={packageVersion} onChange={(event) => {setPackageVersion(event.target.value); markDirty();}} className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-900" />
                  </label>
                  <label className="block text-sm font-medium md:col-span-2">世界名称
                    <input aria-label="世界名称" value={worldName} onChange={(event) => {setWorldName(event.target.value); markDirty();}} className="mt-1 w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-600 dark:bg-slate-900" />
                  </label>
                </div>
              </section>

              <section className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-800">
                <div className="mb-4 flex items-center justify-between gap-3">
                  <div><h3 className="text-lg font-semibold">地点与路线</h3><p className="text-xs text-slate-500">编辑地点基础信息与双向/单向路线。</p></div>
                  <Button variant="secondary" onClick={addLocation}>添加地点</Button>
                </div>
                <div className="space-y-3">
                  {locations.map((location, index) => (
                    <fieldset key={`location-${index}`} className="grid gap-3 rounded border border-slate-200 p-3 md:grid-cols-[1fr_1fr_2fr_auto] dark:border-slate-600">
                      <legend className="px-1 text-xs text-slate-500">地点 {index + 1}</legend>
                      <label className="text-sm">地点 ID
                        <input aria-label={`地点 ${index + 1} ID`} value={location.id} onChange={(event) => updateLocation(index, {id: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900" />
                      </label>
                      <label className="text-sm">地点名称
                        <input aria-label={`地点 ${index + 1} 名称`} value={location.name} onChange={(event) => updateLocation(index, {name: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900" />
                      </label>
                      <label className="text-sm">地点描述
                        <input aria-label={`地点 ${index + 1} 描述`} value={location.description} onChange={(event) => updateLocation(index, {description: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900" />
                      </label>
                      <Button variant="ghost" onClick={() => {setLocations((current) => current.filter((_, itemIndex) => itemIndex !== index)); markDirty();}}>删除</Button>
                    </fieldset>
                  ))}
                </div>
                <div className="mt-5 flex items-center justify-between gap-3">
                  <h4 className="font-medium">路线</h4>
                  <Button variant="secondary" onClick={addRoute}>添加路线</Button>
                </div>
                <div className="mt-3 space-y-3">
                  {routes.map((route, index) => (
                    <fieldset key={`route-${index}`} className="grid gap-3 rounded border border-slate-200 p-3 md:grid-cols-[1fr_1fr_8rem_auto_auto] dark:border-slate-600">
                      <legend className="px-1 text-xs text-slate-500">路线 {index + 1}</legend>
                      <label className="text-sm">起点
                        <select aria-label={`路线 ${index + 1} 起点`} value={route.from} onChange={(event) => updateRoute(index, {from: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900">
                          {locations.map((location) => <option key={location.id} value={location.id}>{location.name || location.id}</option>)}
                        </select>
                      </label>
                      <label className="text-sm">终点
                        <select aria-label={`路线 ${index + 1} 终点`} value={route.to} onChange={(event) => updateRoute(index, {to: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900">
                          {locations.map((location) => <option key={location.id} value={location.id}>{location.name || location.id}</option>)}
                        </select>
                      </label>
                      <label className="text-sm">耗时 tick
                        <input aria-label={`路线 ${index + 1} 耗时`} type="number" min="1" value={route.travel_ticks} onChange={(event) => updateRoute(index, {travel_ticks: Number(event.target.value)})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900" />
                      </label>
                      <label className="flex items-center gap-2 text-sm">
                        <input aria-label={`路线 ${index + 1} 双向`} type="checkbox" checked={route.bidirectional} onChange={(event) => updateRoute(index, {bidirectional: event.target.checked})} />双向
                      </label>
                      <Button variant="ghost" onClick={() => {setRoutes((current) => current.filter((_, itemIndex) => itemIndex !== index)); markDirty();}}>删除</Button>
                    </fieldset>
                  ))}
                  {routes.length === 0 && <p className="text-sm text-slate-500">尚未添加路线。</p>}
                </div>
              </section>

              <section className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-800">
                <div className="mb-4 flex items-center justify-between gap-3">
                  <div><h3 className="text-lg font-semibold">NPC 基础资料</h3><p className="text-xs text-slate-500">编辑角色 ID、名称、描述与初始地点。</p></div>
                  <Button variant="secondary" onClick={addCharacter}>添加 NPC</Button>
                </div>
                <div className="space-y-3">
                  {characters.map((character, index) => (
                    <fieldset key={`character-${index}`} className="grid gap-3 rounded border border-slate-200 p-3 md:grid-cols-2 dark:border-slate-600">
                      <legend className="px-1 text-xs text-slate-500">NPC {index + 1}</legend>
                      <label className="text-sm">NPC ID
                        <input aria-label={`NPC ${index + 1} ID`} value={character.id} onChange={(event) => updateCharacter(index, {id: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900" />
                      </label>
                      <label className="text-sm">NPC 名称
                        <input aria-label={`NPC ${index + 1} 名称`} value={character.name} onChange={(event) => updateCharacter(index, {name: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900" />
                      </label>
                      <label className="text-sm">初始地点
                        <select aria-label={`NPC ${index + 1} 初始地点`} value={character.initial_location_id} onChange={(event) => updateCharacter(index, {initial_location_id: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900">
                          {locations.map((location) => <option key={location.id} value={location.id}>{location.name || location.id}</option>)}
                        </select>
                      </label>
                      <label className="text-sm">描述
                        <input aria-label={`NPC ${index + 1} 描述`} value={character.description} onChange={(event) => updateCharacter(index, {description: event.target.value})} className="mt-1 w-full rounded border px-2 py-1.5 dark:bg-slate-900" />
                      </label>
                      <div className="flex items-center justify-between md:col-span-2">
                        <label className="flex items-center gap-2 text-sm"><input aria-label={`NPC ${index + 1} 存活`} type="checkbox" checked={character.alive} onChange={(event) => updateCharacter(index, {alive: event.target.checked})} />初始存活</label>
                        <Button variant="ghost" onClick={() => {setCharacters((current) => current.filter((_, itemIndex) => itemIndex !== index)); markDirty();}}>删除 NPC</Button>
                      </div>
                    </fieldset>
                  ))}
                  {characters.length === 0 && <p className="text-sm text-slate-500">尚未添加 NPC。</p>}
                </div>
              </section>

              <section className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-800">
                <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 className="text-lg font-semibold">完整文档 JSON（高级）</h3>
                    <p className="mt-1 text-sm text-slate-500">
                      可在此导入或编辑完整内容包文档，包括物品、lore、互动、信念与结局。应用会同步基础表单，但不会立即写入数据库；表单修改后可从表单同步 JSON。
                    </p>
                  </div>
                  <span className="text-xs text-slate-500">文本 {fullDocumentJsonBytes.toLocaleString()} 字节 / 文档上限 1 MiB</span>
                </div>
                <label className="block text-sm font-medium" htmlFor="mvp-full-document-json">完整文档 JSON
                  <textarea
                    id="mvp-full-document-json"
                    data-testid="full-document-json"
                    aria-label="完整文档 JSON"
                    value={fullDocumentJson}
                    onChange={(event) => {
                      setFullDocumentJson(event.target.value);
                      setFullDocumentJsonPending(true);
                      setFullDocumentJsonError(null);
                      markDirty();
                    }}
                    rows={18}
                    spellCheck={false}
                    className="mt-2 w-full rounded border border-slate-300 bg-slate-950 p-3 font-mono text-xs text-slate-100 dark:border-slate-600"
                  />
                </label>
                {fullDocumentJsonBytes > MAX_FULL_DOCUMENT_BYTES && (
                  <p role="status" className="mt-2 text-sm text-amber-700">
                    文本超过 1 MiB；应用时会按紧凑 JSON 的 UTF-8 大小检查后端文档限制。
                  </p>
                )}
                {fullDocumentJsonPending && <p className="mt-2 text-sm text-amber-700">JSON 文本有未应用修改；保存前请先应用，或同步表单 JSON。</p>}
                {fullDocumentJsonError && <p role="alert" className="mt-2 text-sm text-red-600">{fullDocumentJsonError}</p>}
                <div className="mt-3 flex flex-wrap gap-2">
                  <Button variant="secondary" onClick={applyFullDocumentJson}>应用完整文档 JSON</Button>
                  <Button variant="ghost" onClick={syncFullDocumentJsonFromForms}>从表单同步 JSON</Button>
                </div>
              </section>

              <section className="rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-700 dark:bg-slate-800">
                <h3 className="mb-2 text-lg font-semibold">规则 JSON</h3>
                <p className="mb-3 text-sm text-slate-500">仅规则区使用 JSON 编辑；保存时校验顶层为数组，具体规则由服务端诊断。</p>
                <label className="sr-only" htmlFor="mvp-rules-json">规则 JSON</label>
                <textarea
                  id="mvp-rules-json"
                  aria-label="规则 JSON"
                  value={rulesJson}
                  onChange={(event) => {setRulesJson(event.target.value); markDirty();}}
                  rows={12}
                  spellCheck={false}
                  className="w-full rounded border border-slate-300 bg-slate-950 p-3 font-mono text-sm text-slate-100 dark:border-slate-600"
                />
              </section>
              </fieldset>

              <div className="flex flex-wrap gap-2">
                <Button onClick={() => void saveCurrentDraft()} disabled={isSaving || isValidating || isPublishing}>{isSaving ? '保存中…' : '保存草稿'}</Button>
                <Button variant="secondary" onClick={() => void handleValidate()} disabled={isSaving || isValidating || isPublishing}>{isValidating ? '校验中…' : '保存并校验'}</Button>
                <Button variant="danger" onClick={() => void handlePublish()} disabled={isSaving || isValidating || isPublishing}>{isPublishing ? '发布中…' : '发布不可变版本'}</Button>
              </div>

              {diagnostics && (
                <section aria-label="草稿校验诊断" className={`rounded-lg border p-4 ${diagnostics.is_valid ? 'border-green-300 bg-green-50 dark:border-green-800 dark:bg-green-900/20' : 'border-amber-300 bg-amber-50 dark:border-amber-800 dark:bg-amber-900/20'}`}>
                  <h3 className="font-semibold">{diagnostics.is_valid ? '校验通过' : '校验未通过'}</h3>
                  {diagnostics.package_id && <p className="mt-1 text-sm">包 ID：{diagnostics.package_id} · 版本：{diagnostics.pack_version || packageVersion}</p>}
                  {diagnostics.issues.length > 0 ? (
                    <ul className="mt-3 list-disc space-y-1 pl-5 text-sm">
                      {diagnostics.issues.map((issue, index) => <li key={`${issue.code ?? 'issue'}-${index}`}>{issue.severity ? `[${issue.severity}] ` : ''}{issue.message}{issue.path ? `（${issue.path}）` : ''}</li>)}
                    </ul>
                  ) : <p className="mt-2 text-sm">没有诊断问题。</p>}
                </section>
              )}

              {activeDraft.last_published_version_id && (
                <section aria-label="已发布只读版本" className="space-y-3 rounded-lg border border-indigo-300 bg-indigo-50 p-5 dark:border-indigo-800 dark:bg-indigo-900/20">
                  <h3 className="text-lg font-semibold">已发布版本（只读）</h3>
                  <p className="text-sm">版本 ID：<code>{activePublishedVersion?.id ?? activeDraft.last_published_version_id}</code></p>
                  {activePublishedVersion ? <>
                    <p className="text-sm">包：{activePublishedVersion.story_package_id} · {activePublishedVersion.version} · 状态：{activePublishedVersion.status}</p>
                    {activePublishedVersion.world_id && <p className="text-sm">世界 ID：{activePublishedVersion.world_id}</p>}
                    {activePublishedVersion.source_hash && <p className="break-all text-xs text-slate-600">源内容哈希：{activePublishedVersion.source_hash}</p>}
                    <details>
                      <summary className="cursor-pointer text-sm font-medium">只读版本清单</summary>
                      <pre className="mt-2 max-h-80 overflow-auto rounded bg-slate-950 p-3 text-xs text-slate-100">{JSON.stringify(activePublishedVersion.manifest_json, null, 2)}</pre>
                    </details>
                  </> : <p className="text-sm text-slate-600">正在读取不可变版本信息…</p>}
                  <div className="flex flex-wrap items-center gap-3">
                    <Button variant="secondary" onClick={() => void handleStartTrial()} disabled={isStartingTrial || !activePublishedVersion}>
                      {isStartingTrial ? '正在创建试玩…' : '创建试玩链接'}
                    </Button>
                    {trialSessionId && <Link className="font-medium text-indigo-700 underline dark:text-indigo-300" href={`/game/${trialSessionId}`}>进入试玩会话</Link>}
                  </div>
                </section>
              )}
            </>
          ) : (
            <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center dark:border-slate-600 dark:bg-slate-800">
              <p className="text-slate-600 dark:text-slate-300">选择已保存草稿，或创建一个新的数据库草稿开始编辑。</p>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
