const MEASUREMENT_LABELS: Readonly<Record<string, string>> = {
  chest: '胸围',
  length: '衣长',
  pants_length: '裤长',
  outseam: '裤长',
  shoulder: '肩宽',
  sleeve: '袖长',
  waist: '腰围',
  hip: '臀围',
  thigh: '大腿围',
  inseam: '内长',
  rise: '直裆',
  cuff: '袖口',
  neck: '领围',
  bust: '胸围（女装）',
}

const loggedUnknownKeys = new Set<string>()

export function measurementLabel(key: string, category = ''): string {
  const canonical = key.toLowerCase().replace(/_cm$/, '')
  if (canonical === 'length' && ['裤装', 'pants'].includes(category.trim().toLowerCase())) return '裤长'
  if (Object.hasOwn(MEASUREMENT_LABELS, canonical)) return MEASUREMENT_LABELS[canonical]
  if (!loggedUnknownKeys.has(key)) {
    console.info('[尺码表] 未配置中文名称的测量字段：', key)
    loggedUnknownKeys.add(key)
  }
  return key.replace(/_/g, '') || '未命名测量项'
}
