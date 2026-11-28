/** 纯前端数据层的公共类型：与全栈版后端返回的结构保持一致，换回后端时页面不用改。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  metrics: string[]
  /** 与 metrics 一一对应的统计状态；null 表示用记录总数。 */
  metricStatuses?: (string | null)[]
  /** 登记弹窗需要填写的字段，缺省与列表字段一致。 */
  createFields?: string[]
  /** 登记弹窗中的必填字段，缺省与登记字段一致。 */
  requiredFields?: string[]
  /** 执行动作时需要补充的业务字段，例如校核区段、到件钻深。 */
  actionFields?: Record<string, string[]>
  /** 动作弹窗中可以不填的字段，其余字段均必填。 */
  actionOptionalFields?: string[]
  /** 校核类动作执行后展示回执。 */
  receipt?: boolean
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
