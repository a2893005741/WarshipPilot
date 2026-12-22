/**
 * @fileoverview 资源图标域：资源键 i18n 标签、内置图标映射、行动力狗头档位与键序工具。
 * 从 ResourceCards.tsx 原 12-71 行提取，纯搬迁未改动。
 */

import { Box } from 'lucide-react'
import type { Resource } from '../../api/types'
import type { UiKey } from '../../i18n'
/** 资源键 → i18n 标签键映射，卡片标题与选择网格共用。 */
export const resourceLabels: Record<string, UiKey> = {Fuel: 'resource.Fuel', Ammo: 'resource.Ammo', Steel: 'resource.Steel', Bauxite: 'resource.Bauxite', Oil: 'resource.Oil', Coin: 'resource.Coin', Gem: 'resource.Gem', Cube: 'resource.Cube', Pt: 'resource.Pt', ActionPoint: 'resource.ActionPoint', YellowCoin: 'resource.YellowCoin', PurpleCoin: 'resource.PurpleCoin', Core: 'resource.Core', Medal: 'resource.Medal', Merit: 'resource.Merit', GuildCoin: 'resource.GuildCoin', Chip: 'resource.Chip', Distance: 'resource.Distance', ActionAsset: 'resource.ActionAsset'}
const iconBase = import.meta.env.BASE_URL
const iconImages: Record<string, string> = {
  Oil: `${iconBase}oil.webp`,
  Coin: `${iconBase}gold.webp`,
  Gem: `${iconBase}diamond.webp`,
  Cube: `${iconBase}cube.webp`,
  Pt: `${iconBase}pt.webp`,
  ActionPoint: `${iconBase}guild_coin.webp`,
  YellowCoin: `${iconBase}supply_token.webp`,
  PurpleCoin: `${iconBase}special_token.webp`,
  Core: `${iconBase}core_data.webp`,
  Medal: `${iconBase}honor_medal.webp`,
  Merit: `${iconBase}merit.webp`,
  GuildCoin: `${iconBase}stamina.webp`,
  Chip: `${iconBase}cognitive_chips.webp`,
  Distance: `${iconBase}nautical_miles.webp`,
  ActionAsset: `${iconBase}action_asset.webp`,
}

// 行动力越高换越大的狗图，四档从高到低取第一张命中的；未达第一档不换图。
const dogIconTiers = [
  {threshold: 12000, icon: `${iconBase}dog_king.webp`},
  {threshold: 10000, icon: `${iconBase}dog_large.webp`},
  {threshold: 8000, icon: `${iconBase}dog_medium.webp`},
  {threshold: 6000, icon: `${iconBase}dog_small.webp`},
]

/**
 * 行动力卡片的狗头图：总行动力过档才给图标，档位从高到低取第一张命中的。
 * record 为 2020-01-01 占位时间戳表示尚未真正同步过，此时不换图。
 */
export function actionPointDogIcon(resource?: Resource): string | undefined {
  if (!resource || resource.name !== 'ActionPoint') return undefined
  if (resource.record?.startsWith('2020-01-01')) return undefined
  const value = typeof resource.value === 'number' && Number.isFinite(resource.value) ? resource.value : 0
  const total = typeof resource.total === 'number' && Number.isFinite(resource.total) && resource.total >= value
    ? resource.total
    : value
  return dogIconTiers.find(tier => total > tier.threshold)?.icon
}

function WarshipResourceSvg({resourceKey, size}: {resourceKey: string; size: number}) {
  if (resourceKey === 'Fuel') {
    return <svg className="resource-icon-image" width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <rect x="6" y="4" width="12" height="16" rx="2.5" fill="#22c55e" fillOpacity="0.18" stroke="#16a34a" strokeWidth="1.7"/>
      <path d="M6 9h12M6 15h12M9 4v-1.5h6V4" stroke="#16a34a" strokeWidth="1.7" strokeLinecap="round"/>
    </svg>
  }
  if (resourceKey === 'Ammo') {
    return <svg className="resource-icon-image" width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M8.5 20V10.5C8.5 7 10 4 10 4s1.5 3 1.5 6.5V20h-3Zm5 0V11c0-2.8 1.2-5 1.2-5s1.3 2.2 1.3 5v9h-2.5Z" fill="#eab308" fillOpacity="0.22" stroke="#ca8a04" strokeWidth="1.6" strokeLinejoin="round"/>
      <path d="M6.5 20h11" stroke="#ca8a04" strokeWidth="1.7" strokeLinecap="round"/>
    </svg>
  }
  if (resourceKey === 'Steel') {
    return <svg className="resource-icon-image" width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M4 15.5 7.5 8h9l3.5 7.5H4Z" fill="#64748b" fillOpacity="0.22" stroke="#475569" strokeWidth="1.7" strokeLinejoin="round"/>
      <path d="M6.5 11.5h11M7.5 15.5v2.5h9v-2.5" stroke="#475569" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"/>
    </svg>
  }
  return <svg className="resource-icon-image" width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <path d="m12 4 7 4.2v7.6L12 20l-7-4.2V8.2L12 4Z" fill="#f97316" fillOpacity="0.2" stroke="#ea580c" strokeWidth="1.7" strokeLinejoin="round"/>
    <path d="M12 12 5 8.2m7 3.8 7-3.8M12 12v8" stroke="#ea580c" strokeWidth="1.5" strokeLinejoin="round"/>
  </svg>
}

/** 资源图标：优先舰R专用四资图标与内置图标图，缺失时回落到通用箱型图标。 */
export function ResourceIcon({resourceKey, size = 32, src}: {resourceKey: string; size?: number; src?: string}) {
  if (!src && (resourceKey === 'Fuel' || resourceKey === 'Ammo' || resourceKey === 'Steel' || resourceKey === 'Bauxite')) {
    return <WarshipResourceSvg resourceKey={resourceKey} size={size}/>
  }
  const imageSrc = src ?? iconImages[resourceKey]
  return imageSrc ? <img className="resource-icon-image" src={imageSrc} alt="" width={size} height={size} draggable={false}/> : <Box size={Math.round(size * .62)}/>
}
/** 舰R四项资源卡片键序。 */
export const warshipResourceKeys = ['Fuel', 'Ammo', 'Steel', 'Bauxite']
/** 仪表盘卡片的默认选择；「恢复默认」按钮写回的就是这份清单。 */
export const defaultResourceKeys = ['Oil', 'Coin', 'Gem', 'Cube', 'Distance', 'ActionAsset']

/** 返回把 fromKey 移到 toKey 原所在位置后的新顺序数组；两个键相同或任一不存在时原样返回。 */
export function moveResourceKey(keys: string[], fromKey: string, toKey: string): string[] {
  if (fromKey === toKey) return keys
  const from = keys.indexOf(fromKey)
  const to = keys.indexOf(toKey)
  if (from < 0 || to < 0) return keys
  const next = [...keys]
  const moved = next.splice(from, 1)[0]
  if (moved !== undefined) next.splice(to, 0, moved)
  return next
}
