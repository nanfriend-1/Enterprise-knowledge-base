import { useMemo } from 'react'
import { useGetDepartmentsQuery } from './metaApi'

/**
 * 「全公司」是文档可见范围语义（不限部门），不是组织单元，
 * 因此服务端部门字典里不含它，这里固定放在选项首位。
 */
export const ALL_DEPARTMENTS = '全公司'

/** 部门下拉选项：统一由 /api/departments 提供，页面不再写死部门名。 */
export function useDepartmentOptions() {
  const { data } = useGetDepartmentsQuery()
  return useMemo(
    () => [
      { value: ALL_DEPARTMENTS, label: `${ALL_DEPARTMENTS}（不限部门）` },
      ...(data?.items ?? []).map((d) => ({
        value: d.name,
        label: d.headcount > 0 ? `${d.name}（${d.headcount} 人）` : d.name,
      })),
    ],
    [data],
  )
}
