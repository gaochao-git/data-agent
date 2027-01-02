<script setup lang="ts">
/**
 * 本体关系新建/编辑表单（弹窗或右侧内联） + 状态迁移弹窗 + 删除确认（写操作单一入口，无列表 UI）。
 * 从对象树右键发起：关系分组节点→新建（可预选起始对象），关系条目节点→编辑/状态/删除。
 * 关系状态 = 两侧对象状态的较低者（降级自动级联、升级手动迁移）；
 * 连接对象类型/关联列/基数变更属破坏性，提交前需显式确认。
 */
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  changeAdminOntologyRelationTypeStatus,
  deleteAdminOntologyRelationType,
  getAdminOntologyObjectType,
  upsertAdminOntologyRelationType
} from '../../api'
import type { OntologyObjectTypeItem, OntologyObjectTypeStatus, OntologyPropertyItem, OntologyRelationTypeItem } from '../../types'
import OntologyFormSurface from './OntologyFormSurface.vue'
import OntologyRelationStepRail from './OntologyRelationStepRail.vue'
import {
  defaultRelationStatusTarget,
  ONTOLOGY_NAME_PATTERN,
  ONTOLOGY_STATUS_META,
  relationStatusTargets,
  relationStatusUpperBound,
  type ManualOntologyStatus
} from './ontologyMeta'

const props = defineProps({
  // 对象清单：端点候选 + 状态上限计算（父面板已加载，直接复用）
  object_types: { type: Array as () => OntologyObjectTypeItem[], default: () => [] },
  // 已有关系类型：Backing object 向导用于筛选两条前置关联
  relation_types: { type: Array as () => OntologyRelationTypeItem[], default: () => [] },
  // 为 true 时由右侧详情区承载（新建与编辑场景），不渲染弹窗
  inline: { type: Boolean, default: false }
})

const emit = defineEmits<{ saved: [objectTypeNames: string[]] }>()
const visible = defineModel<boolean>('visible', { default: false })

// ---------- 对象属性加载（关联列候选） ----------

// 关系类型归属本体：两端对象必须同属一个本体，属性/详情读取都要带上本体
// （对象名只在本体内唯一，跨本体同名会定位到别的对象）
const formOntologyId = ref<number | null>(null)

const propertyCache = ref<Map<string, OntologyPropertyItem[]>>(new Map())
const propertyCacheKey = (objectTypeName: string) => `${formOntologyId.value ?? 'none'}:${objectTypeName}`

const loadObjectProperties = async (objectTypeName: string) => {
  if (!objectTypeName) return
  const key = propertyCacheKey(objectTypeName)
  if (propertyCache.value.has(key)) return
  try {
    const res = await getAdminOntologyObjectType(objectTypeName, formOntologyId.value)
    if (res.status === 'success' && res.data) {
      propertyCache.value.set(key, res.data.properties || [])
    }
  } catch (err) {
    console.error('获取对象属性失败:', err)
  }
}

const propertiesOf = (objectTypeName: string): OntologyPropertyItem[] =>
  propertyCache.value.get(propertyCacheKey(objectTypeName)) || []

// 保存后作废并重拉端点属性缓存：属性集可能刚被对象编辑表单改动过，
// 缓存只增不减会让关联列候选长期陈旧（甚至引用已删除属性被后端拒绝）。
const refreshObjectProperties = async (objectTypeName: string) => {
  if (!objectTypeName) return
  propertyCache.value.delete(propertyCacheKey(objectTypeName))
  await loadObjectProperties(objectTypeName)
}

// 目标侧关联列只能引用标识属性（FK→PK 红线，与后端校验一致）
const identifiersOf = (objectTypeName: string): string[] =>
  propertiesOf(objectTypeName)
    .filter(p => p.is_identifier)
    .map(p => p.property_name)


// ---------- 新建/编辑表单 ----------

const saving = ref(false)
const creating = ref(false)
const editingName = ref('')
// 编辑态缓存原始行：破坏性变更判定依据（连接对象类型/关联列/基数是否变化）
let editingRow: OntologyRelationTypeItem | null = null
const formName = ref('')
const formFromObject = ref('')
const formToObject = ref('')
const formMultiplicity = ref<'many_to_one' | 'one_to_one'>('many_to_one')
const formFromColumns = ref<string[]>([])
const formToColumns = ref<string[]>([])
const formFromDisplayName = ref('')
const formToDisplayName = ref('')
const formFromVerbalize = ref('')
const formToVerbalize = ref('')
const formDescription = ref('')

// 起始侧关联列候选：one_to_one 要求 from 侧列也引用标识属性（两侧都唯一）
const fromColumnCandidates = computed(() =>
  formMultiplicity.value === 'one_to_one'
    ? identifiersOf(formFromObject.value)
    : propertiesOf(formFromObject.value).map(p => p.property_name)
)

// 切到 one_to_one 时清掉非标识起始列并提示（属性未加载时跳过，避免误清空）
watch(formMultiplicity, value => {
  if (value !== 'one_to_one' || propertiesOf(formFromObject.value).length === 0) return
  const allowed = new Set(identifiersOf(formFromObject.value))
  const invalid = formFromColumns.value.filter(name => !allowed.has(name))
  if (invalid.length === 0) return
  formFromColumns.value = formFromColumns.value.filter(name => allowed.has(name))
  ElMessage.warning(`一对一关系类型的起始侧关联列必须是标识属性，已移除：${invalid.join('、')}`)
})

// 活跃对象才可作为关系端点（后端同样拒绝 deprecated 端点）
// 端点候选只列当前本体下的对象；历史跨本体关系的已选端点保留，避免编辑时选择被清空
const endpointOptions = computed(() => {
  const scoped = props.object_types.filter(item => (item.ontology_id ?? null) === formOntologyId.value)
  const names = new Set(scoped.map(item => item.object_type_name))
  const selected = [formFromObject.value, formToObject.value]
    .filter(name => Boolean(name) && !names.has(name))
    .map(name => props.object_types.find(item => item.object_type_name === name))
    .filter((item): item is OntologyObjectTypeItem => Boolean(item))
  return [...scoped, ...selected]
})

const activeObjectOptions = computed(() => endpointOptions.value.filter(item => item.status !== 'deprecated'))

const objectOf = (objectTypeName: string | undefined) =>
  objectTypeName ? endpointOptions.value.find(item => item.object_type_name === objectTypeName) : undefined

// 跨本体提示：两端对象挂在不同本体（或一侧未挂本体）时提醒确认
const crossOntologyHint = computed(() => {
  if (!formFromObject.value || !formToObject.value) return ''
  const fromObj = objectOf(formFromObject.value)
  const toObj = objectOf(formToObject.value)
  if (!fromObj || !toObj) return ''
  if (fromObj.ontology_id != null && fromObj.ontology_id === toObj.ontology_id) return ''
  return '两端对象类型属于不同本体（或未挂本体）：这会是跨本体导航路径，请确认是有意为之。'
})

const fromObjectDisplayName = computed(() => objectOf(formFromObject.value)?.display_name || '')

const toObjectDisplayName = computed(() => objectOf(formToObject.value)?.display_name || '')

const relationSideNameHint = computed(() => {
  if (!formFromObject.value || !formToObject.value) return ''
  if (formFromDisplayName.value.trim() && formToDisplayName.value.trim()) return ''
  return '建议补齐两侧导航名：一条关系类型双向可遍历，无需另建反向关系。'
})

// ---------- 新建方式选择 + Backing object 配置保存 ----------

type RelationCreationKind = 'foreign_key' | 'backing_object'

const relationFlowSteps = ['关系类型', '关联资源', '关系类型名称', '保存位置'] as const
const relationCreationKind = ref<RelationCreationKind | null>(null)
const backingStep = ref(2)

const makeBackingForm = () => ({
  leftObject: '',
  middleObject: '',
  rightObject: '',
  leftLink: '',
  rightLink: '',
  name: '',
  fromDisplayName: '',
  toDisplayName: '',
  fromVerbalize: '',
  toVerbalize: '',
  description: '',
})

const backingForm = reactive(makeBackingForm())
const backingProperties = ref<OntologyPropertyItem[]>([])
const backingPropertiesLoading = ref(false)
const backingPropertiesError = ref('')
let backingPropertiesRequestId = 0

const formHeading = computed(() => {
  if (!creating.value) return `编辑关系类型：${editingName.value}`
  if (relationCreationKind.value === 'backing_object') return '新建关系类型 · Backing object'
  if (relationCreationKind.value === 'foreign_key') return '新建关系类型 · Foreign key'
  return '新建关系类型'
})

const backingObjectName = (objectTypeName: string | undefined) =>
  objectOf(objectTypeName)?.display_name || objectTypeName || ''

const backingObjectOptionSets = computed(() => {
  const all = activeObjectOptions.value
  const leftUsed = new Set([backingForm.middleObject, backingForm.rightObject].filter(Boolean))
  const middleUsed = new Set([backingForm.leftObject, backingForm.rightObject].filter(Boolean))
  const rightUsed = new Set([backingForm.leftObject, backingForm.middleObject].filter(Boolean))
  const filterOptions = (current: string, used: Set<string>) =>
    all.filter(item => item.object_type_name === current || !used.has(item.object_type_name))
  return {
    left: filterOptions(backingForm.leftObject, leftUsed),
    middle: filterOptions(backingForm.middleObject, middleUsed),
    right: filterOptions(backingForm.rightObject, rightUsed),
  }
})

const backingLinkCandidates = (endpointObject: string, backingObject: string) => {
  if (!endpointObject || !backingObject || endpointObject === backingObject) return []
  const ontologyId = formOntologyId.value ?? null
  return props.relation_types.filter(row => {
    if ((row.ontology_id ?? null) !== ontologyId) return false
    if ((row.relation_kind ?? 'foreign_key') !== 'foreign_key') return false
    return (
      (row.from_object_type_name || '') === backingObject &&
      (row.to_object_type_name || '') === endpointObject
    )
  })
}

const backingLeftLinkCandidates = computed(() =>
  backingLinkCandidates(backingForm.leftObject, backingForm.middleObject)
)
const backingRightLinkCandidates = computed(() =>
  backingLinkCandidates(backingForm.rightObject, backingForm.middleObject)
)

const backingLinkLabel = (row: OntologyRelationTypeItem) =>
  `${row.relation_type_name} · ${backingObjectName(row.from_object_type_name)} → ${backingObjectName(row.to_object_type_name)}`

const backingLeftSelectedLink = computed(() =>
  backingLeftLinkCandidates.value.find(row => row.relation_type_name === backingForm.leftLink) || null
)

const backingRightSelectedLink = computed(() =>
  backingRightLinkCandidates.value.find(row => row.relation_type_name === backingForm.rightLink) || null
)

const backingObjectStatusText = (objectTypeName: string) => {
  const object = objectOf(objectTypeName)
  if (!object) return ''
  return ONTOLOGY_STATUS_META[object.status as keyof typeof ONTOLOGY_STATUS_META]?.label || object.status
}

const backingLinkJoinText = (row: OntologyRelationTypeItem | null) => {
  if (!row) return ''
  const fromColumns = (row.from_columns || []).join('、')
  const toColumns = (row.to_columns || []).join('、')
  return fromColumns && toColumns
    ? `${row.from_object_type_name}.${fromColumns} → ${row.to_object_type_name}.${toColumns}`
    : ''
}

const syncBackingLinks = () => {
  const left = backingLeftLinkCandidates.value
  if (!left.some(row => row.relation_type_name === backingForm.leftLink)) {
    backingForm.leftLink = left.length === 1 ? left[0]?.relation_type_name || '' : ''
  }
  const right = backingRightLinkCandidates.value
  if (!right.some(row => row.relation_type_name === backingForm.rightLink)) {
    backingForm.rightLink = right.length === 1 ? right[0]?.relation_type_name || '' : ''
  }
}

const backingResourceHint = computed(() => {
  if (!backingForm.leftObject || !backingForm.middleObject || !backingForm.rightObject) {
    return '请选择左对象类型、对象支撑与右对象类型'
  }
  if (new Set([backingForm.leftObject, backingForm.middleObject, backingForm.rightObject]).size !== 3) {
    return '左对象类型、对象支撑与右对象类型不能相同'
  }
  if (backingLeftLinkCandidates.value.length === 0) {
    return `还没有「${backingObjectName(backingForm.middleObject)} → ${backingObjectName(backingForm.leftObject)}」的多对一前置关系`
  }
  if (!backingForm.leftLink) return '请选择左对象类型与对象支撑之间的前置关系'
  if (backingRightLinkCandidates.value.length === 0) {
    return `还没有「${backingObjectName(backingForm.middleObject)} → ${backingObjectName(backingForm.rightObject)}」的多对一前置关系`
  }
  if (!backingForm.rightLink) return '请选择对象支撑与右对象类型之间的前置关系'
  return ''
})

const backingResourcesReady = computed(() => !backingResourceHint.value)

const backingNameError = computed(() => {
  const name = backingForm.name.trim()
  if (!name) return '请填写关系类型 API 名'
  if (!ONTOLOGY_NAME_PATTERN.test(name)) return '关系类型 API 名仅允许字母、数字、下划线，长度 1-128'
  if (!creating.value && name === editingName.value) return ''
  if (props.relation_types.some(row => row.relation_type_name === name)) return `已存在关系类型：${name}`
  return ''
})

const backingCanNext = computed(() => {
  if (backingStep.value === 2) return backingResourcesReady.value
  if (backingStep.value === 3) return !backingNameError.value
  return false
})

const resetBackingForm = () => {
  Object.assign(backingForm, makeBackingForm())
  backingStep.value = 2
  backingProperties.value = []
  backingPropertiesError.value = ''
  backingPropertiesLoading.value = false
  backingPropertiesRequestId += 1
}

const loadBackingProperties = async (objectTypeName: string) => {
  const requestId = ++backingPropertiesRequestId
  backingPropertiesError.value = ''
  if (!objectTypeName) {
    backingProperties.value = []
    backingPropertiesLoading.value = false
    return
  }
  backingPropertiesLoading.value = true
  backingProperties.value = []
  try {
    const res = await getAdminOntologyObjectType(objectTypeName, formOntologyId.value)
    if (requestId !== backingPropertiesRequestId) return
    if (res.status === 'success' && res.data) {
      backingProperties.value = res.data.properties || []
    } else {
      backingPropertiesError.value = res.msg || '获取对象支撑属性失败'
    }
  } catch (err) {
    if (requestId !== backingPropertiesRequestId) return
    backingPropertiesError.value = '获取对象支撑属性失败，请稍后重试'
    console.error('获取对象支撑属性失败:', err)
  } finally {
    if (requestId === backingPropertiesRequestId) backingPropertiesLoading.value = false
  }
}

watch(() => backingForm.middleObject, objectTypeName => {
  void loadBackingProperties(objectTypeName)
})

const selectRelationKind = (kind: RelationCreationKind) => {
  // 编辑态锁定关系实现方式，避免 FK 表单 payload 覆盖已有 backing 关系
  if (!creating.value) return
  relationCreationKind.value = kind
  if (kind === 'backing_object') {
    backingStep.value = 2
    syncBackingLinks()
  }
}

const backToRelationKindChoice = () => {
  if (!creating.value) return
  relationCreationKind.value = null
  backingStep.value = 2
}

const onBackingObjectChange = () => {
  syncBackingLinks()
}

const swapBackingObjects = () => {
  const leftObject = backingForm.leftObject
  const rightObject = backingForm.rightObject
  const leftLink = backingForm.leftLink
  const rightLink = backingForm.rightLink
  backingForm.leftObject = rightObject
  backingForm.rightObject = leftObject
  backingForm.leftLink = rightLink
  backingForm.rightLink = leftLink
  syncBackingLinks()
}

const nextBackingStep = () => {
  if (!backingCanNext.value || backingStep.value >= 4) return
  backingStep.value += 1
}

const previousBackingStep = () => {
  if (backingStep.value <= 2) {
    if (creating.value) backToRelationKindChoice()
    else visible.value = false
    return
  }
  backingStep.value -= 1
}

const resetForm = () => {
  formName.value = ''
  formFromObject.value = ''
  formToObject.value = ''
  formMultiplicity.value = 'many_to_one'
  formFromColumns.value = []
  formToColumns.value = []
  formFromDisplayName.value = ''
  formToDisplayName.value = ''
  formFromVerbalize.value = ''
  formToVerbalize.value = ''
  formDescription.value = ''
}

const openCreate = (prefillFromObject = '', ontologyId: number | null = null) => {
  creating.value = true
  editingName.value = ''
  formOntologyId.value = ontologyId
  relationCreationKind.value = null
  resetForm()
  resetBackingForm()
  if (prefillFromObject) {
    formFromObject.value = prefillFromObject
    backingForm.leftObject = prefillFromObject
    void loadObjectProperties(prefillFromObject)
  }
  visible.value = true
}

const openEdit = (row: OntologyRelationTypeItem) => {
  creating.value = false
  editingName.value = row.relation_type_name
  editingRow = row
  resetForm()
  resetBackingForm()
  // 关系归属取自起始对象类型所在本体；按该本体限定端点候选与详情读取
  formOntologyId.value = row.ontology_id ?? null
  formName.value = row.relation_type_name
  if ((row.relation_kind ?? 'foreign_key') === 'backing_object') {
    relationCreationKind.value = 'backing_object'
    const backingObject =
      row.backing_object_type_name ||
      props.object_types.find(item => item.id === row.backing_object_type_id)?.object_type_name ||
      ''
    const leftLink =
      row.left_to_backing_link_type_name ||
      props.relation_types.find(item => item.id === row.left_to_backing_link_type_id)?.relation_type_name ||
      ''
    const rightLink =
      row.backing_to_right_link_type_name ||
      props.relation_types.find(item => item.id === row.backing_to_right_link_type_id)?.relation_type_name ||
      ''
    Object.assign(backingForm, {
      leftObject: row.from_object_type_name || '',
      middleObject: backingObject,
      rightObject: row.to_object_type_name || '',
      leftLink,
      rightLink,
      name: row.relation_type_name,
      fromDisplayName: row.from_display_name,
      toDisplayName: row.to_display_name,
      fromVerbalize: row.from_verbalize,
      toVerbalize: row.to_verbalize,
      description: row.description
    })
    visible.value = true
    return
  }
  relationCreationKind.value = 'foreign_key'
  formFromObject.value = row.from_object_type_name || ''
  formToObject.value = row.to_object_type_name || ''
  formMultiplicity.value = row.multiplicity === 'one_to_one' ? 'one_to_one' : 'many_to_one'
  formFromColumns.value = [...(row.from_columns || [])]
  formToColumns.value = [...(row.to_columns || [])]
  formFromDisplayName.value = row.from_display_name
  formToDisplayName.value = row.to_display_name
  formFromVerbalize.value = row.from_verbalize
  formToVerbalize.value = row.to_verbalize
  formDescription.value = row.description
  // 预取两端对象属性供关联列回显
  void loadObjectProperties(formFromObject.value)
  void loadObjectProperties(formToObject.value)
  visible.value = true
}

// 端点对象变化：清空关联列选择并预取属性
const onFromObjectChange = (objectTypeName: string) => {
  formFromColumns.value = []
  if (objectTypeName) void loadObjectProperties(objectTypeName)
}

const onToObjectChange = (objectTypeName: string) => {
  formToColumns.value = []
  if (objectTypeName) void loadObjectProperties(objectTypeName)
}

// 破坏性变更：连接对象类型/关联列/基数变化（编辑态）
const isStructuralChanged = (row: OntologyRelationTypeItem) =>
  (row.relation_kind ?? 'foreign_key') !== 'foreign_key' ||
  row.from_object_type_name !== formFromObject.value ||
  row.to_object_type_name !== formToObject.value ||
  JSON.stringify([...(row.from_columns || [])].sort()) !== JSON.stringify([...formFromColumns.value].sort()) ||
  JSON.stringify([...(row.to_columns || [])].sort()) !== JSON.stringify([...formToColumns.value].sort()) ||
  row.multiplicity !== formMultiplicity.value

const saveRelation = async () => {
  const name = formName.value.trim()
  if (!name) {
    ElMessage.warning('请填写关系类型 API 名')
    return
  }
  if (!ONTOLOGY_NAME_PATTERN.test(name)) {
    ElMessage.warning('关系类型 API 名仅允许字母、数字、下划线，长度 1-128')
    return
  }
  if (!formFromObject.value || !formToObject.value) {
    ElMessage.warning('请选择起始对象类型与目标对象类型')
    return
  }
  if (formFromObject.value === formToObject.value) {
    ElMessage.warning('起始对象类型与目标对象类型不能相同（自关联请用 junction 对象类型表达）')
    return
  }
  if (formFromColumns.value.length === 0 || formToColumns.value.length === 0) {
    ElMessage.warning('请选择起始侧和目标侧的关联列（当前仅支持单列）')
    return
  }
  if (formFromColumns.value.length > 1 || formToColumns.value.length > 1) {
    ElMessage.warning('当前对象关系仅支持单列外键 → 标识属性关联，请每侧只保留一个关联列')
    return
  }
  if (formFromColumns.value.length !== formToColumns.value.length) {
    ElMessage.warning('两侧关联列必须等长且一一对应')
    return
  }
  if (formMultiplicity.value === 'one_to_one') {
    const allowed = new Set(identifiersOf(formFromObject.value))
    const invalid = formFromColumns.value.filter(name => !allowed.has(name))
    if (invalid.length > 0) {
      ElMessage.warning(`一对一关系类型的起始侧关联列必须引用起始对象类型的标识属性：${invalid.join('、')}`)
      return
    }
  }
  let confirmDestructive = false
  if (!creating.value && editingRow && isStructuralChanged(editingRow)) {
    try {
      await ElMessageBox.confirm(
        '关系类型的连接对象类型、关联列或基数变更属于破坏性变更，可能影响已发布的本体导航路径，确定继续？',
        '破坏性变更确认',
        { type: 'warning', confirmButtonText: '继续提交', cancelButtonText: '取消' }
      )
      confirmDestructive = true
    } catch {
      return
    }
  }
  saving.value = true
  try {
    const res = await upsertAdminOntologyRelationType(name, {
      ontology_id: formOntologyId.value,
      from_object_type_name: formFromObject.value,
      to_object_type_name: formToObject.value,
      multiplicity: formMultiplicity.value,
      from_columns: formFromColumns.value,
      to_columns: formToColumns.value,
      from_display_name: formFromDisplayName.value.trim(),
      to_display_name: formToDisplayName.value.trim(),
      from_verbalize: formFromVerbalize.value.trim(),
      to_verbalize: formToVerbalize.value.trim(),
      description: formDescription.value.trim(),
      allow_overwrite: !creating.value,
      confirm_destructive: confirmDestructive
    })
    if (res.status === 'success') {
      ElMessage.success('保存成功')
      visible.value = false
      // 端点属性集可能在本次编辑期间被改过：作废缓存并重拉，避免关联列候选陈旧
      void refreshObjectProperties(formFromObject.value)
      void refreshObjectProperties(formToObject.value)
      emit('saved', [formFromObject.value, formToObject.value])
    } else {
      ElMessage.error(res.msg || '保存失败')
    }
  } catch (err) {
    // 拦截器已弹出具体错误原因（如目标侧必须引用标识属性），不再重复提示
    console.error('保存本体关系失败:', err)
  } finally {
    saving.value = false
  }
}

const backingStructuralChanged = (row: OntologyRelationTypeItem) =>
  (row.relation_kind ?? 'foreign_key') !== 'backing_object' ||
  row.from_object_type_name !== backingForm.leftObject ||
  row.to_object_type_name !== backingForm.rightObject ||
  row.backing_object_type_name !== backingForm.middleObject ||
  row.left_to_backing_link_type_name !== backingForm.leftLink ||
  row.backing_to_right_link_type_name !== backingForm.rightLink

const saveBackingRelation = async () => {
  if (backingStep.value !== 4) return
  if (!backingResourcesReady.value) {
    ElMessage.warning(backingResourceHint.value || '请先选择完整的对象支撑关系资源')
    return
  }
  if (backingNameError.value) {
    ElMessage.warning(backingNameError.value)
    return
  }
  const name = backingForm.name.trim()
  let confirmDestructive = false
  if (!creating.value && editingRow && backingStructuralChanged(editingRow)) {
    try {
      await ElMessageBox.confirm(
        'Backing object 关系的对象支撑、左右对象类型或前置关系变更属于破坏性变更，可能影响已有导航和关系属性，确定继续？',
        '破坏性变更确认',
        { type: 'warning', confirmButtonText: '继续提交', cancelButtonText: '取消' }
      )
      confirmDestructive = true
    } catch {
      return
    }
  }
  saving.value = true
  try {
    const res = await upsertAdminOntologyRelationType(name, {
      ontology_id: formOntologyId.value,
      relation_kind: 'backing_object',
      from_object_type_name: backingForm.leftObject,
      to_object_type_name: backingForm.rightObject,
      multiplicity: 'many_to_many',
      from_columns: [],
      to_columns: [],
      backing_object_type_name: backingForm.middleObject,
      left_to_backing_link_type_name: backingForm.leftLink,
      backing_to_right_link_type_name: backingForm.rightLink,
      from_display_name: backingForm.fromDisplayName.trim(),
      to_display_name: backingForm.toDisplayName.trim(),
      from_verbalize: backingForm.fromVerbalize.trim(),
      to_verbalize: backingForm.toVerbalize.trim(),
      description: backingForm.description.trim(),
      allow_overwrite: !creating.value,
      confirm_destructive: confirmDestructive
    })
    if (res.status === 'success') {
      ElMessage.success('保存成功')
      visible.value = false
      for (const objectTypeName of [
        backingForm.leftObject,
        backingForm.middleObject,
        backingForm.rightObject
      ]) {
        void refreshObjectProperties(objectTypeName)
      }
      emit('saved', [
        ...new Set(
          [backingForm.leftObject, backingForm.middleObject, backingForm.rightObject].filter(Boolean)
        )
      ])
    } else {
      ElMessage.error(res.msg || '保存失败')
    }
  } catch (err) {
    console.error('保存 Backing object 关系失败:', err)
  } finally {
    saving.value = false
  }
}

// ---------- 删除（右键发起，确认框兜底） ----------

const remove = async (row: OntologyRelationTypeItem) => {
  try {
    await ElMessageBox.confirm(`确定删除关系类型「${row.relation_type_name}」？（软删）`, '删除关系类型', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消'
    })
  } catch {
    return
  }
  try {
    const res = await deleteAdminOntologyRelationType(row.relation_type_name, row.ontology_id)
    if (res.status === 'success') {
      ElMessage.success('删除成功')
      emit('saved', [row.from_object_type_name || '', row.to_object_type_name || ''])
    } else {
      ElMessage.error(res.msg || '删除失败')
    }
  } catch (err) {
    // 拦截器已弹出具体错误原因，不再重复提示
    console.error('删除本体关系失败:', err)
  }
}

// ---------- 状态迁移（升级手动，上限 = 两侧对象状态的较低者） ----------

const statusDialogVisible = ref(false)
const statusSaving = ref(false)
const statusRow = ref<OntologyRelationTypeItem | null>(null)
const statusTarget = ref<ManualOntologyStatus>('experimental')

const objectStatusOf = (objectTypeName: string | undefined): OntologyObjectTypeStatus | undefined =>
  objectOf(objectTypeName)?.status ||
  props.object_types.find(item => item.object_type_name === objectTypeName)?.status

// 上限 = 两侧对象状态的较低者；任一端废弃时关系只随对象级联，不可手动迁移。
// 对象清单由父面板传全量 allObjects（不受工具栏筛选影响），否则端点被筛掉会退化成 draft 上限、无法升级。
const statusUpperBound = computed(() =>
  relationStatusUpperBound(
    objectStatusOf(statusRow.value?.from_object_type_name),
    objectStatusOf(statusRow.value?.to_object_type_name),
    statusRow.value?.relation_kind === 'backing_object'
      ? objectStatusOf(statusRow.value?.backing_object_type_name)
      : undefined
  )
)

const statusOptions = computed(() => relationStatusTargets(statusRow.value?.status, statusUpperBound.value))

const boundHint = computed(() => {
  const bound = statusUpperBound.value
  if (!statusRow.value) return ''
  if (bound === 'deprecated') {
    return statusRow.value.relation_kind === 'backing_object'
      ? '连接对象类型或对象支撑已废弃：关系类型状态随对象类型级联为废弃，不可手动迁移。'
      : '连接对象类型已废弃：关系类型状态随对象类型级联为废弃，不可手动迁移。'
  }
  if (!bound) return '无法确定关联对象状态，请刷新后重试。'
  const boundScope =
    statusRow.value.relation_kind === 'backing_object' ? '两端及对象支撑状态' : '两侧对象类型'
  return `关系类型状态不得高于${boundScope}的较低者（当前上限：${ONTOLOGY_STATUS_META[bound].label}）；对象类型升级后可再升级关系类型。`
})

const openStatus = (row: OntologyRelationTypeItem) => {
  statusRow.value = row
  // 默认选中第一个合法目标（合法目标已排除当前状态）：避免默认值与当前状态相同导致
  // 「确认迁移」变成无操作提交却仍提示“状态已更新”。
  statusTarget.value = defaultRelationStatusTarget(row.status, statusUpperBound.value) ?? 'experimental'
  statusDialogVisible.value = true
}

const confirmStatus = async () => {
  if (!statusRow.value) return
  if (statusTarget.value === statusRow.value.status) {
    ElMessage.warning('目标状态不能与当前状态相同，请选择其他目标状态')
    return
  }
  if (!statusOptions.value.includes(statusTarget.value)) {
    ElMessage.warning('目标状态超出关联对象状态上限或不可迁移，请刷新后重试')
    return
  }
  statusSaving.value = true
  try {
    const res = await changeAdminOntologyRelationTypeStatus(
      statusRow.value.relation_type_name,
      { status: statusTarget.value, ontology_id: statusRow.value.ontology_id }
    )
    if (res.status === 'success') {
      ElMessage.success(`状态已更新为 ${ONTOLOGY_STATUS_META[statusTarget.value].label}`)
      statusDialogVisible.value = false
      emit('saved', [statusRow.value.from_object_type_name || '', statusRow.value.to_object_type_name || ''])
    } else {
      ElMessage.error(res.msg || '状态变更失败')
    }
  } catch (err) {
    // 拦截器已弹出具体错误原因（如超过对象状态上限），不再重复提示
    console.error('本体关系状态变更失败:', err)
  } finally {
    statusSaving.value = false
  }
}

defineExpose({ openCreate, openEdit, openStatus, remove })
</script>

<template>
  <!-- 新建/编辑表单（右侧内联或弹窗） -->
  <OntologyFormSurface v-model="visible" :inline="inline" width="min(680px, 94vw)">
    <template #header>
      <div v-if="creating && relationCreationKind !== 'foreign_key'">
        <div class="text-[20px] font-semibold leading-6 tracking-tight text-slate-800">新建关系类型</div>
        <div class="mt-0.5 text-[11px] leading-5 text-slate-500">
          {{ relationCreationKind === 'backing_object'
            ? '通过中间对象连接左右两个对象，并继承它的属性。'
            : '选择一种定义对象实例间关联的方式。' }}
        </div>
      </div>
      <span v-else class="text-base font-medium text-slate-800">
        {{ formHeading }}
      </span>
    </template>
    <div
      :class="inline ? 'flex flex-col gap-3 pr-1' : 'flex max-h-[66vh] flex-col gap-3 overflow-y-auto pr-1'"
    >
      <template v-if="creating && relationCreationKind === null">
        <div class="flex flex-col gap-4 sm:flex-row sm:gap-5">
          <div class="hidden sm:block sm:w-[184px]">
            <OntologyRelationStepRail :current-step="1" />
          </div>
          <div class="flex min-w-0 flex-1 flex-col gap-4">
        <div data-testid="relation-kind-chooser">
          <div class="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">Step 1 / 4</div>
          <div class="mt-1 text-[21px] font-semibold leading-7 tracking-tight text-slate-800">关系类型</div>
          <div class="mt-1 text-xs leading-5 text-slate-500">
            选择一种定义对象实例间关联的方式。
          </div>
        </div>
        <div class="flex flex-col gap-2">
          <button
            type="button"
            class="flex items-start gap-3 rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-blue-300 hover:bg-blue-50/40"
            data-testid="choose-foreign-key"
            @click="selectRelationKind('foreign_key')"
          >
            <span class="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
              <i class="fa-solid fa-key text-xs"></i>
            </span>
            <span class="min-w-0 flex-1">
              <span class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-semibold text-slate-800">Foreign key</span>
                <span class="rounded-full border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] text-slate-500">当前支持</span>
              </span>
              <span class="mt-1 block text-xs leading-5 text-slate-500">
                用起始对象的单列外键属性匹配目标对象的标识属性，适用于多对一、一对一。
              </span>
            </span>
            <i class="fa-solid fa-chevron-right mt-1 text-[10px] text-slate-300"></i>
          </button>
          <button
            type="button"
            class="flex items-start gap-3 rounded-xl border border-slate-200 bg-white p-3 text-left transition hover:border-orange-300 hover:bg-orange-50/40"
            data-testid="choose-backing-object"
            @click="selectRelationKind('backing_object')"
          >
            <span class="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-orange-50 text-orange-600">
              <i class="fa-solid fa-diagram-project text-xs"></i>
            </span>
            <span class="min-w-0 flex-1">
              <span class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-semibold text-slate-800">Backing object</span>
                <span class="rounded-full border border-orange-200 bg-orange-50 px-1.5 py-0.5 text-[10px] text-amber-700">本次新增</span>
              </span>
              <span class="mt-1 block text-xs leading-5 text-slate-500">
                通过一个中间对象连接左对象类型与右对象类型，由对象支撑提供关系的附加属性。
              </span>
            </span>
            <i class="fa-solid fa-chevron-right mt-1 text-[10px] text-slate-300"></i>
          </button>
          <div class="flex items-start gap-3 rounded-xl border border-dashed border-slate-200 bg-slate-50/60 p-3 text-left opacity-60">
            <span class="mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-400">
              <i class="fa-solid fa-table text-xs"></i>
            </span>
            <span class="min-w-0 flex-1">
              <span class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-semibold text-slate-600">Join table dataset</span>
                <span class="rounded-full border border-slate-200 bg-white px-1.5 py-0.5 text-[10px] text-slate-400">暂不支持</span>
              </span>
              <span class="mt-1 block text-xs leading-5 text-slate-400">
                使用包含两端对象主键的关联表连接对象，当前版本暂未开放。
              </span>
            </span>
          </div>
        </div>
        <div class="rounded-lg border border-blue-100 bg-blue-50 p-2.5 text-[11px] leading-5 text-blue-700">
          <i class="fa-solid fa-circle-info mr-1"></i>
          Backing object 需要已创建的对象类型和两条前置关系类型；下一步会自动从当前本体中筛选。
        </div>
          </div>
        </div>
      </template>

      <template v-else-if="relationCreationKind === 'backing_object'">
        <div class="flex flex-col gap-3" data-testid="backing-object-flow">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <button
              v-if="creating"
              type="button"
              class="inline-flex items-center gap-1 text-[11px] text-slate-500 hover:text-blue-600"
              data-testid="backing-back-to-kind"
              @click="backToRelationKindChoice"
            >
              <i class="fa-solid fa-arrow-left text-[10px]"></i>
              切换关系类型方式
            </button>
            <span class="text-[10px] text-amber-600">
              {{ creating ? '创建 Backing object 关系' : '编辑 Backing object 关系' }}
            </span>
          </div>

          <div class="flex flex-col gap-4 sm:flex-row sm:gap-5">
            <div class="hidden sm:block sm:w-[184px]">
              <OntologyRelationStepRail :current-step="backingStep" />
            </div>
            <div class="flex min-w-0 flex-1 flex-col gap-4">
          <div>
            <div class="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">
              Step {{ backingStep }} / 4
            </div>
            <div class="mt-1 text-[21px] font-semibold leading-7 tracking-tight text-slate-800">
              {{ relationFlowSteps[backingStep - 1] }}
            </div>
            <div v-if="backingStep === 2" class="mt-1 text-xs leading-5 text-slate-500">
              选择左对象类型、对象支撑和右对象类型，再选择两条已建关系类型作为前置关联。对象支撑会提供关系的真实属性。
            </div>
            <div v-else-if="backingStep === 3" class="mt-1 text-xs leading-5 text-slate-500">
              设置关系类型名称与两端导航语义。
            </div>
            <div v-else class="mt-1 text-xs leading-5 text-slate-500">
              确认对象链路、关系名称与保存位置后提交。
            </div>
          </div>

          <template v-if="backingStep === 2">
            <div
              class="flex flex-wrap items-center gap-x-2.5 gap-y-1 rounded-lg border px-2.5 py-2 text-[11px] leading-5"
              :class="backingResourcesReady
                ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                : 'border-amber-100 bg-amber-50 text-amber-700'"
            >
              <span class="inline-flex items-center gap-1 font-semibold">
                <i :class="backingResourcesReady ? 'fa-solid fa-circle-check' : 'fa-solid fa-circle-info'"></i>
                {{ backingResourcesReady ? '前置资源已就绪' : '还有前置资源未就绪' }}
              </span>
              <span :class="backingResourcesReady ? 'text-emerald-700/80' : 'text-amber-700/80'">
                {{ backingResourcesReady ? '3 个对象类型 · 2 条前置关系' : backingResourceHint }}
              </span>
              <span class="ml-auto text-[10px] text-slate-400">仅使用已创建项</span>
            </div>

            <section
              class="rounded-xl border border-slate-200 bg-gradient-to-b from-white to-blue-50/30 p-3.5"
              aria-label="Backing object 对象链路"
            >
              <div class="mb-3 flex items-center justify-between gap-2">
                <div class="flex min-w-0 items-center gap-2">
                  <span class="text-[10.5px] font-semibold uppercase tracking-[0.1em] text-slate-500">对象链路</span>
                  <span class="truncate text-[10.5px] text-slate-400">三个对象类型互不相同</span>
                </div>
                <button
                  type="button"
                  class="inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 text-[10.5px] text-slate-500 transition hover:bg-white hover:text-blue-600"
                  @click="swapBackingObjects"
                >
                  <i class="fa-solid fa-arrow-right-arrow-left text-[10px]"></i>
                  交换左右对象类型
                </button>
              </div>

              <div class="grid grid-cols-1 items-stretch gap-2 sm:grid-cols-[minmax(0,1fr)_54px_minmax(0,1.15fr)_54px_minmax(0,1fr)]">
                <div class="flex min-w-0 flex-col gap-2 rounded-xl border border-slate-200 bg-white p-2.5" data-testid="backing-left-field">
                  <div class="flex items-center justify-between gap-2 text-[10px] font-semibold uppercase tracking-[0.08em] text-slate-400">
                    <span>左对象类型</span><span>LEFT</span>
                  </div>
                  <div class="flex items-center gap-2">
                    <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
                      <i class="fa-solid fa-cube text-xs"></i>
                    </span>
                    <el-select
                      v-model="backingForm.leftObject"
                      size="small"
                      filterable
                      :empty-values="[null, undefined]"
                      placeholder="选择左对象类型"
                      class="!w-full"
                      data-testid="backing-left-select"
                      @change="onBackingObjectChange"
                    >
                      <el-option
                        v-for="item in backingObjectOptionSets.left"
                        :key="item.object_type_name"
                        :label="`${item.display_name} (${item.object_type_name})`"
                        :value="item.object_type_name"
                      />
                    </el-select>
                  </div>
                  <div class="flex items-center justify-between gap-2 pl-10 text-[10px]">
                    <span class="truncate font-mono text-slate-400">{{ backingForm.leftObject || '—' }}</span>
                    <span v-if="backingForm.leftObject" class="inline-flex shrink-0 items-center gap-1 text-slate-500">
                      <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>{{ backingObjectStatusText(backingForm.leftObject) }}
                    </span>
                  </div>
                </div>

                <div class="hidden flex-col items-center justify-center gap-1 text-slate-300 sm:flex" aria-hidden="true">
                  <span class="text-[9px] text-slate-400">前置关联 1</span>
                  <svg class="h-4 w-full" viewBox="0 0 54 16" preserveAspectRatio="none">
                    <path d="M2 8h50M9 4 3 8l6 4M45 4l6 4-6 4" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" />
                  </svg>
                </div>

                <div class="flex min-w-0 flex-col gap-2 rounded-xl border border-orange-200 bg-orange-50/40 p-2.5" data-testid="backing-middle-field">
                  <div class="flex items-center justify-between gap-2 text-[10px] font-semibold uppercase tracking-[0.08em] text-amber-600">
                    <span>对象支撑</span><span>BACKING</span>
                  </div>
                  <div class="flex items-center gap-2">
                    <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-orange-100 text-orange-600">
                      <i class="fa-solid fa-diagram-project text-xs"></i>
                    </span>
                    <el-select
                      v-model="backingForm.middleObject"
                      size="small"
                      filterable
                      :empty-values="[null, undefined]"
                      placeholder="选择对象支撑"
                      class="!w-full"
                      data-testid="backing-middle-select"
                      @change="onBackingObjectChange"
                    >
                      <el-option
                        v-for="item in backingObjectOptionSets.middle"
                        :key="item.object_type_name"
                        :label="`${item.display_name} (${item.object_type_name})`"
                        :value="item.object_type_name"
                      />
                    </el-select>
                  </div>
                  <div class="flex items-center justify-between gap-2 pl-10 text-[10px]">
                    <span class="truncate font-mono text-slate-400">{{ backingForm.middleObject || '—' }}</span>
                    <span v-if="backingForm.middleObject" class="inline-flex shrink-0 items-center gap-1 text-slate-500">
                      <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>{{ backingObjectStatusText(backingForm.middleObject) }}
                    </span>
                  </div>
                </div>

                <div class="hidden flex-col items-center justify-center gap-1 text-slate-300 sm:flex" aria-hidden="true">
                  <span class="text-[9px] text-slate-400">前置关联 2</span>
                  <svg class="h-4 w-full" viewBox="0 0 54 16" preserveAspectRatio="none">
                    <path d="M2 8h50M9 4 3 8l6 4M45 4l6 4-6 4" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" />
                  </svg>
                </div>

                <div class="flex min-w-0 flex-col gap-2 rounded-xl border border-slate-200 bg-white p-2.5" data-testid="backing-right-field">
                  <div class="flex items-center justify-between gap-2 text-[10px] font-semibold uppercase tracking-[0.08em] text-slate-400">
                    <span>右对象类型</span><span>RIGHT</span>
                  </div>
                  <div class="flex items-center gap-2">
                    <span class="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600">
                      <i class="fa-solid fa-cube text-xs"></i>
                    </span>
                    <el-select
                      v-model="backingForm.rightObject"
                      size="small"
                      filterable
                      :empty-values="[null, undefined]"
                      placeholder="选择右对象类型"
                      class="!w-full"
                      data-testid="backing-right-select"
                      @change="onBackingObjectChange"
                    >
                      <el-option
                        v-for="item in backingObjectOptionSets.right"
                        :key="item.object_type_name"
                        :label="`${item.display_name} (${item.object_type_name})`"
                        :value="item.object_type_name"
                      />
                    </el-select>
                  </div>
                  <div class="flex items-center justify-between gap-2 pl-10 text-[10px]">
                    <span class="truncate font-mono text-slate-400">{{ backingForm.rightObject || '—' }}</span>
                    <span v-if="backingForm.rightObject" class="inline-flex shrink-0 items-center gap-1 text-slate-500">
                      <span class="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>{{ backingObjectStatusText(backingForm.rightObject) }}
                    </span>
                  </div>
                </div>
              </div>

              <div class="mt-3 flex items-start gap-1.5 text-[10.5px] leading-5 text-slate-500">
                <i class="fa-solid fa-circle-info mt-0.5 text-[10px] text-slate-400"></i>
                <span>左右对象类型只决定最终关系的导航方向；前置关联按外键所在侧筛选（对象支撑 → 端点对象类型），关系本身仍可双向遍历。</span>
              </div>
            </section>

            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <section class="rounded-xl border border-slate-200 bg-white p-3" data-testid="backing-left-link-picker">
                <div class="mb-2 flex items-start justify-between gap-2">
                  <div class="min-w-0">
                    <div class="text-[9.5px] font-semibold uppercase tracking-[0.07em] text-slate-400">前置关联 1 / 2</div>
                    <div class="mt-0.5 flex flex-wrap items-center gap-1 text-[12px] font-semibold text-slate-700">
                      {{ backingObjectName(backingForm.leftObject) || '左对象类型' }}
                      <span class="text-slate-300">↔</span>
                      {{ backingObjectName(backingForm.middleObject) || '对象支撑' }}
                    </div>
                  </div>
                  <span
                    class="shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-medium"
                    :class="backingLeftLinkCandidates.length === 0
                      ? 'border-red-200 bg-red-50 text-red-600'
                      : backingLeftLinkCandidates.length > 1
                        ? 'border-amber-200 bg-amber-50 text-amber-700'
                        : 'border-emerald-200 bg-emerald-50 text-emerald-700'"
                  >
                    {{ backingLeftLinkCandidates.length }} 条可用
                  </span>
                </div>
                <el-select
                  v-model="backingForm.leftLink"
                  size="small"
                  filterable
                  :disabled="backingLeftLinkCandidates.length === 0"
                  placeholder="选择前置关系类型"
                  class="!w-full"
                  data-testid="backing-left-link-select"
                >
                  <el-option
                    v-for="row in backingLeftLinkCandidates"
                    :key="row.relation_type_name"
                    :label="backingLinkLabel(row)"
                    :value="row.relation_type_name"
                  />
                </el-select>
                <div v-if="backingLeftSelectedLink" class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-slate-500">
                  <span class="inline-flex items-center gap-1 font-medium text-slate-600">
                    {{ backingObjectName(backingLeftSelectedLink.from_object_type_name) }}
                    <i class="fa-solid fa-arrow-right text-[9px] text-slate-300"></i>
                    {{ backingObjectName(backingLeftSelectedLink.to_object_type_name) }}
                  </span>
                  <span class="ml-auto font-mono text-[10px] text-slate-400">{{ backingLinkJoinText(backingLeftSelectedLink) }}</span>
                </div>
                <div
                  v-if="backingForm.leftObject && backingForm.middleObject && backingLeftLinkCandidates.length === 0"
                  class="mt-1 text-[11px] leading-5 text-amber-600"
                >
                  这两个对象之间还没有已建关系类型，请先创建。
                </div>
                <div
                  v-else-if="backingLeftLinkCandidates.length > 1 && !backingForm.leftLink"
                  class="mt-1 text-[11px] leading-5 text-amber-600"
                >
                  有 {{ backingLeftLinkCandidates.length }} 条可用前置关系，请选择一条。
                </div>
              </section>

              <section class="rounded-xl border border-slate-200 bg-white p-3" data-testid="backing-right-link-picker">
                <div class="mb-2 flex items-start justify-between gap-2">
                  <div class="min-w-0">
                    <div class="text-[9.5px] font-semibold uppercase tracking-[0.07em] text-slate-400">前置关联 2 / 2</div>
                    <div class="mt-0.5 flex flex-wrap items-center gap-1 text-[12px] font-semibold text-slate-700">
                      {{ backingObjectName(backingForm.middleObject) || '对象支撑' }}
                      <span class="text-slate-300">↔</span>
                      {{ backingObjectName(backingForm.rightObject) || '右对象类型' }}
                    </div>
                  </div>
                  <span
                    class="shrink-0 rounded-full border px-1.5 py-0.5 text-[10px] font-medium"
                    :class="backingRightLinkCandidates.length === 0
                      ? 'border-red-200 bg-red-50 text-red-600'
                      : backingRightLinkCandidates.length > 1
                        ? 'border-amber-200 bg-amber-50 text-amber-700'
                        : 'border-emerald-200 bg-emerald-50 text-emerald-700'"
                  >
                    {{ backingRightLinkCandidates.length }} 条可用
                  </span>
                </div>
                <el-select
                  v-model="backingForm.rightLink"
                  size="small"
                  filterable
                  :disabled="backingRightLinkCandidates.length === 0"
                  placeholder="选择前置关系类型"
                  class="!w-full"
                  data-testid="backing-right-link-select"
                >
                  <el-option
                    v-for="row in backingRightLinkCandidates"
                    :key="row.relation_type_name"
                    :label="backingLinkLabel(row)"
                    :value="row.relation_type_name"
                  />
                </el-select>
                <div v-if="backingRightSelectedLink" class="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-slate-500">
                  <span class="inline-flex items-center gap-1 font-medium text-slate-600">
                    {{ backingObjectName(backingRightSelectedLink.from_object_type_name) }}
                    <i class="fa-solid fa-arrow-right text-[9px] text-slate-300"></i>
                    {{ backingObjectName(backingRightSelectedLink.to_object_type_name) }}
                  </span>
                  <span class="ml-auto font-mono text-[10px] text-slate-400">{{ backingLinkJoinText(backingRightSelectedLink) }}</span>
                </div>
                <div
                  v-if="backingForm.middleObject && backingForm.rightObject && backingRightLinkCandidates.length === 0"
                  class="mt-1 text-[11px] leading-5 text-amber-600"
                >
                  这两个对象之间还没有已建关系类型，请先创建。
                </div>
                <div
                  v-else-if="backingRightLinkCandidates.length > 1 && !backingForm.rightLink"
                  class="mt-1 text-[11px] leading-5 text-amber-600"
                >
                  有 {{ backingRightLinkCandidates.length }} 条可用前置关系，请选择一条。
                </div>
              </section>
            </div>

            <section class="rounded-xl border border-slate-200 bg-white p-3.5" data-testid="backing-properties">
              <div class="flex items-center justify-between gap-2">
                <div class="flex items-baseline gap-2">
                  <span class="text-[10.5px] font-semibold uppercase tracking-[0.06em] text-slate-500">对象支撑属性</span>
                  <span v-if="backingForm.middleObject" class="font-mono text-[10px] text-slate-400">{{ backingForm.middleObject }}</span>
                </div>
                <span class="text-[10px] text-slate-400">自动继承</span>
              </div>
              <div v-if="!backingForm.middleObject" class="mt-2 text-[11px] leading-5 text-slate-400">
                选择对象支撑后，会读取该对象的真实属性。
              </div>
              <div v-else-if="backingPropertiesLoading" class="mt-2 text-[11px] text-slate-400">
                <i class="fa-solid fa-spinner fa-spin mr-1"></i>正在读取对象支撑属性…
              </div>
              <div v-else-if="backingPropertiesError" class="mt-2 text-[11px] leading-5 text-red-500">
                <i class="fa-solid fa-triangle-exclamation mr-1"></i>{{ backingPropertiesError }}
              </div>
              <div v-else-if="backingProperties.length === 0" class="mt-2 text-[11px] text-slate-400">
                该对象暂无可展示的属性。
              </div>
              <div v-else class="mt-2 flex flex-wrap gap-1.5">
                <span
                  v-for="property in backingProperties"
                  :key="property.property_name"
                  class="inline-flex items-center gap-1 rounded border border-slate-200 bg-white px-1.5 py-1 text-[10px] text-slate-600"
                >
                  <i v-if="property.is_identifier" class="fa-solid fa-key text-[9px] text-amber-500"></i>
                  {{ property.display_name || property.property_name }}
                  <span class="font-mono text-[10px] text-slate-400">{{ property.property_name }}</span>
                  <span class="text-[9px] text-slate-300">{{ property.value_type }}</span>
                  <span v-if="property.description" class="text-[10px] text-slate-500">
                    · {{ property.description }}
                  </span>
                </span>
              </div>
              <div class="mt-2 text-[10px] leading-5 text-slate-400">属性来自对象支撑本身，关系类型无需重复定义。</div>
            </section>
          </template>

          <template v-else-if="backingStep === 3">
            <div class="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div class="sm:col-span-2">
                <div class="mb-1 text-xs text-slate-500">关系类型 API 名（创建后不可改）</div>
                <el-input
                  v-model="backingForm.name"
                  size="small"
                  :disabled="!creating"
                  maxlength="128"
                  placeholder="关系类型 API 名"
                  class="font-mono"
                  data-testid="backing-api-name"
                />
                <div v-if="backingNameError" class="mt-1 text-[11px] leading-5 text-red-500" data-testid="backing-name-error">
                  {{ backingNameError }}
                </div>
              </div>
              <div>
                <div class="mb-1 text-xs text-slate-500">正向导航名</div>
                <el-input
                  v-model="backingForm.fromDisplayName"
                  size="small"
                  maxlength="128"
                  placeholder="例如：包含产品"
                  data-testid="backing-forward-name"
                />
                <div v-if="backingForm.leftObject && backingForm.rightObject" class="mt-1 text-[10px] text-slate-400">
                  {{ backingObjectName(backingForm.leftObject) }} → {{ backingObjectName(backingForm.rightObject) }}
                </div>
              </div>
              <div>
                <div class="mb-1 text-xs text-slate-500">反向导航名</div>
                <el-input
                  v-model="backingForm.toDisplayName"
                  size="small"
                  maxlength="128"
                  placeholder="例如：所属订单"
                  data-testid="backing-reverse-name"
                />
                <div v-if="backingForm.leftObject && backingForm.rightObject" class="mt-1 text-[10px] text-slate-400">
                  {{ backingObjectName(backingForm.rightObject) }} → {{ backingObjectName(backingForm.leftObject) }}
                </div>
              </div>
              <div>
                <div class="mb-1 text-xs text-slate-500">正向自然语言模式（可选）</div>
                <el-input
                  v-model="backingForm.fromVerbalize"
                  size="small"
                  maxlength="255"
                  placeholder='例如 "{from} 包含 {to}"'
                />
              </div>
              <div>
                <div class="mb-1 text-xs text-slate-500">反向自然语言模式（可选）</div>
                <el-input
                  v-model="backingForm.toVerbalize"
                  size="small"
                  maxlength="255"
                  placeholder='例如 "{to} 出现在 {from} 中"'
                />
              </div>
              <div class="sm:col-span-2">
                <div class="mb-1 text-xs text-slate-500">描述（可选）</div>
                <el-input
                  v-model="backingForm.description"
                  size="small"
                  maxlength="255"
                  placeholder="关系类型业务含义"
                />
              </div>
            </div>
            <div class="rounded-lg border border-blue-100 bg-blue-50 p-2.5 text-[11px] leading-5 text-blue-700">
              <i class="fa-solid fa-circle-info mr-1"></i>
              关系类型 API 名创建后不可修改；保存后会进入当前本体的关系类型目录。
            </div>
          </template>

          <template v-else>
            <div class="rounded-lg border border-slate-200 bg-white p-3" data-testid="backing-summary">
              <div class="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">保存位置</div>
              <div class="mt-1 text-xs font-medium text-slate-700">当前本体 · 关系类型</div>
              <div class="mt-1 text-[10px] leading-5 text-slate-400">保存位置由当前关系类型所属本体决定。</div>
            </div>
            <div class="rounded-lg border border-slate-200 bg-slate-50/60 p-3">
              <div class="text-[10px] font-semibold uppercase tracking-[0.12em] text-slate-400">对象链路</div>
              <div class="mt-2 grid grid-cols-3 gap-2 text-center">
                <div class="rounded-md border border-slate-200 bg-white px-2 py-2">
                  <div class="text-[9px] font-semibold uppercase tracking-wide text-slate-400">左对象类型</div>
                  <div class="mt-0.5 text-xs font-semibold text-slate-700">{{ backingObjectName(backingForm.leftObject) }}</div>
                  <div class="mt-0.5 font-mono text-[9px] text-slate-400">{{ backingForm.leftObject }}</div>
                </div>
                <div class="rounded-md border border-orange-200 bg-orange-50 px-2 py-2">
                  <div class="text-[9px] font-semibold uppercase tracking-wide text-amber-600">对象支撑</div>
                  <div class="mt-0.5 text-xs font-semibold text-slate-700">{{ backingObjectName(backingForm.middleObject) }}</div>
                  <div class="mt-0.5 font-mono text-[9px] text-slate-400">{{ backingForm.middleObject }}</div>
                </div>
                <div class="rounded-md border border-slate-200 bg-white px-2 py-2">
                  <div class="text-[9px] font-semibold uppercase tracking-wide text-slate-400">右对象类型</div>
                  <div class="mt-0.5 text-xs font-semibold text-slate-700">{{ backingObjectName(backingForm.rightObject) }}</div>
                  <div class="mt-0.5 font-mono text-[9px] text-slate-400">{{ backingForm.rightObject }}</div>
                </div>
              </div>
              <div class="mt-2 grid grid-cols-1 gap-1 text-[11px] leading-5 text-slate-500 sm:grid-cols-2">
                <div><span class="text-slate-400">前置关联 1：</span><span class="font-mono text-slate-600">{{ backingForm.leftLink || '—' }}</span></div>
                <div><span class="text-slate-400">前置关联 2：</span><span class="font-mono text-slate-600">{{ backingForm.rightLink || '—' }}</span></div>
              </div>
            </div>
            <div class="rounded-lg border border-slate-200 bg-white p-3">
              <div class="grid grid-cols-1 gap-5 sm:grid-cols-2">
                <div>
                  <div class="text-[10px] uppercase tracking-[0.12em] text-slate-400">关系类型 API 名</div>
                  <div class="mt-1 break-all font-mono text-xs text-slate-700">{{ backingForm.name }}</div>
                </div>
                <div>
                  <div class="text-[10px] uppercase tracking-[0.12em] text-slate-400">关系类型</div>
                  <div class="mt-1 text-xs text-slate-700">Backing object</div>
                </div>
                <div>
                  <div class="text-[10px] uppercase tracking-[0.12em] text-slate-400">正向导航名</div>
                  <div class="mt-1 text-xs text-slate-700">{{ backingForm.fromDisplayName || '—' }}</div>
                </div>
                <div>
                  <div class="text-[10px] uppercase tracking-[0.12em] text-slate-400">反向导航名</div>
                  <div class="mt-1 text-xs text-slate-700">{{ backingForm.toDisplayName || '—' }}</div>
                </div>
                <div class="sm:col-span-2">
                  <div class="text-[10px] uppercase tracking-[0.12em] text-slate-400">描述</div>
                  <div class="mt-1 text-xs leading-5 text-slate-700">{{ backingForm.description || '—' }}</div>
                </div>
              </div>
            </div>
            <div class="rounded-lg border border-slate-200 bg-white p-3">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="text-xs font-medium text-slate-600">对象支撑提供的属性</div>
                <span class="text-[10px] text-slate-400">{{ backingProperties.length }} 个</span>
              </div>
              <div v-if="backingProperties.length === 0" class="mt-2 text-[11px] text-slate-400">未读取到属性。</div>
              <div v-else class="mt-2 flex flex-wrap gap-1.5">
                <span
                  v-for="property in backingProperties"
                  :key="property.property_name"
                  class="inline-flex items-center gap-1 rounded border border-slate-200 bg-slate-50 px-1.5 py-1 text-[10px] text-slate-600"
                >
                  <i v-if="property.is_identifier" class="fa-solid fa-key text-[9px] text-amber-500"></i>
                  {{ property.display_name || property.property_name }}
                  <span class="font-mono text-[10px] text-slate-400">{{ property.property_name }}</span>
                  <span v-if="property.description" class="text-[10px] text-slate-500">
                    · {{ property.description }}
                  </span>
                </span>
              </div>
            </div>
            <div class="rounded-lg border border-amber-200 bg-amber-50 p-2.5 text-[11px] leading-5 text-amber-700">
              <i class="fa-solid fa-circle-info mr-1"></i>
              保存后可在关系类型详情中查看对象支撑与两条前置关系。
            </div>
          </template>
            </div>
          </div>
        </div>
      </template>

      <template v-else>
        <button
          v-if="creating"
          type="button"
          class="inline-flex w-fit items-center gap-1 text-[11px] text-slate-500 hover:text-blue-600"
          data-testid="fk-back-to-kind"
          @click="backToRelationKindChoice"
        >
          <i class="fa-solid fa-arrow-left text-[10px]"></i>
          切换关系类型方式
        </button>
      <div class="grid grid-cols-2 gap-3">
        <div>
          <div class="mb-1 text-xs text-slate-500">关系类型 API 名（创建后不可改）</div>
          <el-input v-model="formName" size="small" :disabled="!creating" placeholder="关系类型 API 名" class="font-mono" />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">基数（多对多请用 junction 对象类型表达）</div>
          <el-radio-group v-model="formMultiplicity" size="small">
            <el-radio-button value="many_to_one">多对一 (N:1)</el-radio-button>
            <el-radio-button value="one_to_one">一对一 (1:1)</el-radio-button>
          </el-radio-group>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">起始对象类型（from）</div>
          <el-select
            v-model="formFromObject"
            size="small"
            filterable
            :empty-values="[null, undefined]"
            placeholder="选择起始对象类型"
            class="!w-full"
            @change="onFromObjectChange"
          >
            <el-option
              v-for="item in activeObjectOptions"
              :key="item.object_type_name"
              :label="`${item.display_name} (${item.object_type_name})`"
              :value="item.object_type_name"
            />
          </el-select>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">目标对象类型（to）</div>
          <el-select
            v-model="formToObject"
            size="small"
            filterable
            :empty-values="[null, undefined]"
            placeholder="选择目标对象类型"
            class="!w-full"
            @change="onToObjectChange"
          >
            <el-option
              v-for="item in activeObjectOptions"
              :key="item.object_type_name"
              :label="`${item.display_name} (${item.object_type_name})`"
              :value="item.object_type_name"
            />
          </el-select>
        </div>
      </div>

      <div
        v-if="crossOntologyHint"
        class="rounded-lg border border-amber-100 bg-amber-50 p-2.5 text-[11px] leading-5 text-amber-600"
      >
        <i class="fa-solid fa-triangle-exclamation mr-1"></i>{{ crossOntologyHint }}
      </div>

      <div class="grid grid-cols-2 gap-3">
        <div>
          <div class="mb-1 text-xs text-slate-500">起始侧关联列（属性 API 名，外键侧）</div>
          <el-select
            v-model="formFromColumns"
            size="small"
            multiple
            :multiple-limit="1"
            filterable
            :empty-values="[null, undefined]"
            placeholder="选择起始侧属性"
            class="!w-full"
          >
            <el-option
              v-for="name in fromColumnCandidates"
              :key="name"
              :label="name"
              :value="name"
            />
          </el-select>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">目标侧关联列（必须是对方标识属性）</div>
          <el-select
            v-model="formToColumns"
            size="small"
            multiple
            :multiple-limit="1"
            filterable
            :empty-values="[null, undefined]"
            placeholder="选择目标侧标识属性"
            class="!w-full"
          >
            <el-option v-for="name in identifiersOf(formToObject)" :key="name" :label="name" :value="name" />
          </el-select>
        </div>
      </div>

      <div class="text-[11px] leading-5 text-slate-500">
        <i class="fa-solid fa-circle-info mr-1"></i>
        当前对象关系仅支持单列外键 → 标识属性关联；如需多列匹配，请先在对象属性中合成为稳定的单列标识键。
      </div>

      <div
        class="rounded-lg border border-blue-100 bg-blue-50 p-2.5 text-[11px] leading-5 text-blue-700"
      >
        <i class="fa-solid fa-arrow-right-arrow-left mr-1"></i>
        一条关系类型有起始侧和目标侧两个导航方向，可双向遍历。两侧导航名分别描述“从当前对象出发能到达什么”，不创建反向关系类型。
      </div>

      <div class="grid grid-cols-2 gap-3">
        <div>
          <div class="mb-1 text-xs text-slate-500">起始侧导航名</div>
          <el-input
            v-model="formFromDisplayName"
            size="small"
            maxlength="128"
            :placeholder="toObjectDisplayName ? `如 所属${toObjectDisplayName}` : '如 所属商户'"
          />
          <div v-if="formFromObject && formToObject" class="mt-1 text-[10px] text-slate-400">
            {{ fromObjectDisplayName || formFromObject }} → {{ toObjectDisplayName || formToObject }}
          </div>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">目标侧导航名</div>
          <el-input
            v-model="formToDisplayName"
            size="small"
            maxlength="128"
            :placeholder="fromObjectDisplayName ? `如 名下${fromObjectDisplayName}` : '如 名下订单'"
          />
          <div v-if="formFromObject && formToObject" class="mt-1 text-[10px] text-slate-400">
            {{ toObjectDisplayName || formToObject }} → {{ fromObjectDisplayName || formFromObject }}
          </div>
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">起始侧自然语言模式</div>
          <el-input v-model="formFromVerbalize" size="small" maxlength="255" placeholder='如 "{from} 归属于 {to}"' />
        </div>
        <div>
          <div class="mb-1 text-xs text-slate-500">目标侧自然语言模式</div>
          <el-input v-model="formToVerbalize" size="small" maxlength="255" placeholder='如 "{to} 拥有 {from}"' />
        </div>
      </div>
      <div v-if="relationSideNameHint" class="text-[11px] leading-5 text-amber-600">
        <i class="fa-solid fa-circle-info mr-1"></i>{{ relationSideNameHint }}
      </div>

      <div>
        <div class="mb-1 text-xs text-slate-500">描述</div>
        <el-input v-model="formDescription" size="small" maxlength="255" placeholder="关系类型业务含义（可选）" />
      </div>
      </template>
    </div>
    <template #footer>
      <template v-if="creating && relationCreationKind === null">
        <el-button size="small" @click="visible = false">取消</el-button>
      </template>
      <template v-else-if="relationCreationKind === 'backing_object'">
        <el-button size="small" @click="previousBackingStep">
          {{ backingStep === 2 ? (creating ? '返回选择方式' : '取消') : '上一步' }}
        </el-button>
        <el-button
          v-if="backingStep < 4"
          type="primary"
          size="small"
          :disabled="!backingCanNext"
          data-testid="backing-next"
          @click="nextBackingStep"
        >
          下一步
        </el-button>
        <el-button
          v-else
          type="primary"
          size="small"
          :loading="saving"
          data-testid="backing-save"
          @click="saveBackingRelation"
        >
          保存
        </el-button>
      </template>
      <template v-else>
        <el-button size="small" @click="visible = false">取消</el-button>
        <el-button type="primary" size="small" :loading="saving" @click="saveRelation">保存</el-button>
      </template>
    </template>
  </OntologyFormSurface>

  <!-- 状态迁移弹窗 -->
  <el-dialog v-model="statusDialogVisible" width="min(520px, 94vw)" :append-to-body="true">
    <template #header>
      <span class="text-base font-medium text-slate-800">状态迁移：{{ statusRow?.relation_type_name }}</span>
    </template>
    <div v-if="statusRow" class="flex flex-col gap-3">
      <div class="flex items-center gap-2 text-xs text-slate-500">
        <span>当前状态</span>
        <el-tag
          size="small"
          :type="ONTOLOGY_STATUS_META[statusRow.status as keyof typeof ONTOLOGY_STATUS_META]?.tagType || 'info'"
          effect="plain"
        >
          {{ ONTOLOGY_STATUS_META[statusRow.status as keyof typeof ONTOLOGY_STATUS_META]?.label || statusRow.status }}
        </el-tag>
        <span>{{ ONTOLOGY_STATUS_META[statusRow.status as keyof typeof ONTOLOGY_STATUS_META]?.hint }}</span>
      </div>
      <div
        v-if="statusRow.status !== 'deprecated'"
        class="rounded-lg border border-blue-100 bg-blue-50 p-2.5 text-[11px] leading-5 text-blue-700"
      >
        {{ boundHint }}
      </div>
      <div
        v-else
        class="rounded-lg border border-red-100 bg-red-50 p-2.5 text-[11px] leading-5 text-red-600"
      >
        deprecated 为终态且不可逆；关系类型状态随连接对象类型级联。
      </div>
      <div v-if="statusRow.status !== 'deprecated'">
        <div class="mb-1 text-xs text-slate-500">目标状态</div>
        <el-select v-model="statusTarget" size="small" :empty-values="[null, undefined]" class="!w-full">
          <el-option
            v-for="status in statusOptions"
            :key="status"
            :label="`${ONTOLOGY_STATUS_META[status].label}（${ONTOLOGY_STATUS_META[status].hint}）`"
            :value="status"
          />
        </el-select>
        <div v-if="statusOptions.length === 0" class="mt-1 text-[11px] text-slate-400">
          当前无可选目标状态（已达上限或与当前状态相同）。
        </div>
      </div>
    </div>
    <template #footer>
      <el-button size="small" @click="statusDialogVisible = false">取消</el-button>
      <el-button
        v-if="statusRow?.status !== 'deprecated' && statusOptions.length > 0"
        type="primary"
        size="small"
        :loading="statusSaving"
        @click="confirmStatus"
      >
        确认迁移
      </el-button>
    </template>
  </el-dialog>
</template>
