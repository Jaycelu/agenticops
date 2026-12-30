<template>
  <div class="trend-chart-wrap" :style="{ width: width || '100%' }">
    <div v-if="props.yLabel || props.series.length" class="trend-chart-meta">
      <span v-if="props.yLabel" class="trend-y-label">{{ props.yLabel }}</span>
      <ul class="trend-legend" aria-label="图例">
        <li v-for="(s, si) in props.series" :key="s.label" class="trend-legend-item">
          <span
            class="trend-legend-swatch"
            :class="{ dashed: si % 2 === 1 }"
            :style="{ borderTopColor: resolveColor(s.color) }"
            aria-hidden="true"
          ></span>
          <span>{{ s.label }}</span>
        </li>
      </ul>
    </div>
    <div
      class="trend-chart"
      ref="rootRef"
      :style="{ height: height || '200px' }"
      tabindex="0"
      role="img"
      :aria-label="chartAriaLabel"
      @pointermove="onPointerMove"
      @pointerleave="hoverIndex = null"
      @keydown="onKeydown"
    >
      <canvas ref="canvasRef"></canvas>
      <div v-if="emptyReason" class="empty app-empty">{{ emptyReason }}</div>
      <div
        v-if="hoverIndex !== null && !emptyReason"
        class="trend-tooltip"
        :style="tooltipStyle"
        role="status"
        aria-live="polite"
      >
        <div class="trend-tooltip-title">{{ props.labels[hoverIndex] || `#${hoverIndex + 1}` }}</div>
        <div v-for="s in props.series" :key="s.label" class="trend-tooltip-row">
          <span class="trend-tooltip-dot" :style="{ background: resolveColor(s.color) }" aria-hidden="true"></span>
          <span>{{ s.label }}</span>
          <strong>{{ formatValue(s.values[hoverIndex]) }}</strong>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

type SeriesItem = { label: string; color: string; values: number[] }

const props = withDefaults(defineProps<{
  series?: SeriesItem[]
  labels?: string[]
  width?: string
  height?: string
  showGrid?: boolean
  yLabel?: string
}>(), {
  series: () => [],
  labels: () => [],
  showGrid: true,
})

const rootRef = ref<HTMLDivElement | null>(null)
const canvasRef = ref<HTMLCanvasElement | null>(null)
const hoverIndex = ref<number | null>(null)
let resizeObs: ResizeObserver | null = null
let themeObs: MutationObserver | null = null
let logicalWidth = 0
let logicalHeight = 0
let lastPadLeft = 48
let lastPlotWidth = 0

const PAD = { top: 12, right: 16, bottom: 28 }

function resolveColor(name: string): string {
  if (name.startsWith('--')) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#2457d6'
  }
  return name
}

function cleanValues(values: number[]): number[] {
  return values.map((v) => (Number.isFinite(v) ? v : 0))
}

function formatValue(val: number | undefined): string {
  if (val === undefined || !Number.isFinite(val)) return '-'
  return Number.isInteger(val) ? String(val) : val.toFixed(1)
}

const maxLen = computed(() => props.series.reduce((m, s) => Math.max(m, s.values.length), 0))

const emptyReason = computed(() => {
  if (!props.series.length || maxLen.value === 0) return '暂无趋势数据'
  const allInvalid = props.series.every((s) => s.values.every((v) => !Number.isFinite(v)))
  if (allInvalid) return '暂无有效趋势数据'
  if (maxLen.value === 1) return `仅 1 个数据点：${props.series.map((s) => `${s.label} ${formatValue(s.values[0])}`).join('，')}`
  const allZero = props.series.every((s) => cleanValues(s.values).every((v) => v === 0))
  if (allZero) return '当前时间窗口暂无事件'
  return ''
})

const chartAriaLabel = computed(() => {
  if (emptyReason.value) return emptyReason.value
  const parts = props.series.map((s) => {
    const vals = cleanValues(s.values)
    const total = vals.reduce((a, b) => a + b, 0)
    const peak = Math.max(...vals)
    return `${s.label} 合计 ${formatValue(total)}，峰值 ${formatValue(peak)}`
  })
  return `趋势图（${maxLen.value} 个时间点）：${parts.join('；')}`
})

const tooltipStyle = computed(() => {
  if (hoverIndex.value === null || maxLen.value < 2 || lastPlotWidth <= 0) return {}
  const ratio = hoverIndex.value / Math.max(maxLen.value - 1, 1)
  const x = lastPadLeft + lastPlotWidth * ratio
  const alignRight = ratio > 0.68
  return alignRight
    ? { right: `${Math.max(8, logicalWidth - x + 10)}px`, top: '8px' }
    : { left: `${Math.max(8, x + 10)}px`, top: '8px' }
})

function computeNiceScale(rawMin: number, rawMax: number): { min: number; max: number; ticks: number[] } {
  const min = rawMin >= 0 ? 0 : Math.floor(rawMin)
  if (rawMax <= min) {
    const top = Math.max(4, min + 4)
    const step = (top - min) / 4
    return { min, max: top, ticks: Array.from({ length: 5 }, (_, i) => top - step * i) }
  }
  const span = rawMax - min
  const rawStep = span / 4
  const mag = Math.pow(10, Math.floor(Math.log10(rawStep)))
  const norm = rawStep / mag
  let niceStep = mag
  if (norm > 5) niceStep = 10 * mag
  else if (norm > 2) niceStep = 5 * mag
  else if (norm > 1) niceStep = 2 * mag
  niceStep = Math.max(1, niceStep)
  const niceMax = Math.ceil(rawMax / niceStep) * niceStep
  const ticks: number[] = []
  for (let v = niceMax; v >= min; v -= niceStep) {
    ticks.push(v)
    if (ticks.length >= 6) break
  }
  if (ticks[ticks.length - 1] !== min) ticks.push(min)
  return { min, max: niceMax, ticks }
}

function draw() {
  const canvas = canvasRef.value
  if (!canvas || logicalWidth <= 0 || logicalHeight <= 0) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, logicalWidth, logicalHeight)
  if (emptyReason.value) return

  let rawMin = Infinity
  let rawMax = -Infinity
  for (const s of props.series) {
    for (const v of cleanValues(s.values)) {
      if (v < rawMin) rawMin = v
      if (v > rawMax) rawMax = v
    }
  }
  const scale = computeNiceScale(rawMin, rawMax)
  ctx.font = '12px ui-sans-serif, -apple-system, sans-serif'
  const widestTick = scale.ticks.reduce((m, t) => Math.max(m, ctx.measureText(String(t)).width), 20)
  const padLeft = Math.ceil(widestTick + 14)
  const pw = logicalWidth - padLeft - PAD.right
  const ph = logicalHeight - PAD.top - PAD.bottom
  if (pw <= 10 || ph <= 10) return
  lastPadLeft = padLeft
  lastPlotWidth = pw

  const yRange = scale.max - scale.min || 1
  const xStep = pw / Math.max(maxLen.value - 1, 1)

  // horizontal gridlines & Y ticks
  const gridColor = resolveColor('--app-border')
  const textMuted = resolveColor('--app-text-muted')
  ctx.textAlign = 'right'
  ctx.textBaseline = 'middle'
  for (const tick of scale.ticks) {
    const y = PAD.top + ph - ((tick - scale.min) / yRange) * ph
    if (props.showGrid) {
      ctx.strokeStyle = gridColor
      ctx.lineWidth = 1
      ctx.setLineDash([])
      ctx.beginPath()
      ctx.moveTo(padLeft, y)
      ctx.lineTo(padLeft + pw, y)
      ctx.stroke()
    }
    ctx.fillStyle = textMuted
    ctx.fillText(String(tick), padLeft - 8, y)
  }

  // x-axis labels
  ctx.fillStyle = textMuted
  ctx.textAlign = 'center'
  ctx.textBaseline = 'bottom'
  const labelEvery = Math.max(1, Math.ceil(maxLen.value / 7))
  for (let i = 0; i < maxLen.value; i++) {
    if (i % labelEvery !== 0 && i !== maxLen.value - 1) continue
    const x = padLeft + xStep * i
    ctx.fillText(props.labels[i] || String(i), x, logicalHeight - 4)
  }

  // hover guide line
  if (hoverIndex.value !== null && hoverIndex.value >= 0 && hoverIndex.value < maxLen.value) {
    const hx = padLeft + xStep * hoverIndex.value
    ctx.save()
    ctx.strokeStyle = resolveColor('--app-border-strong')
    ctx.lineWidth = 1
    ctx.setLineDash([4, 3])
    ctx.beginPath()
    ctx.moveTo(hx, PAD.top)
    ctx.lineTo(hx, PAD.top + ph)
    ctx.stroke()
    ctx.restore()
  }

  // data series (use dash pattern on odd series so color is not the sole cue)
  for (let si = 0; si < props.series.length; si++) {
    const s = props.series[si]
    const values = cleanValues(s.values)
    const color = resolveColor(s.color)
    ctx.save()
    ctx.strokeStyle = color
    ctx.lineWidth = 2
    ctx.setLineDash(si % 2 === 1 ? [6, 4] : [])
    ctx.beginPath()
    for (let i = 0; i < values.length; i++) {
      const x = padLeft + xStep * i
      const y = PAD.top + ph - ((values[i] - scale.min) / yRange) * ph
      if (i === 0) ctx.moveTo(x, y)
      else ctx.lineTo(x, y)
    }
    ctx.stroke()
    ctx.restore()

    const dotEvery = Math.max(1, Math.ceil(maxLen.value / 12))
    ctx.fillStyle = color
    for (let i = 0; i < values.length; i++) {
      const isHover = i === hoverIndex.value
      if (!isHover && i % dotEvery !== 0 && i !== values.length - 1) continue
      const x = padLeft + xStep * i
      const y = PAD.top + ph - ((values[i] - scale.min) / yRange) * ph
      ctx.beginPath()
      ctx.arc(x, y, isHover ? 4.5 : 2.5, 0, Math.PI * 2)
      ctx.fill()
    }
  }
}

function resize() {
  if (!rootRef.value || !canvasRef.value) return
  const rect = rootRef.value.getBoundingClientRect()
  if (rect.width <= 0 || rect.height <= 0) return
  const dpr = window.devicePixelRatio || 1
  logicalWidth = rect.width
  logicalHeight = rect.height
  canvasRef.value.width = Math.round(logicalWidth * dpr)
  canvasRef.value.height = Math.round(logicalHeight * dpr)
  canvasRef.value.style.width = `${logicalWidth}px`
  canvasRef.value.style.height = `${logicalHeight}px`
  const ctx = canvasRef.value.getContext('2d')
  if (ctx) {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  }
  draw()
}

function onPointerMove(event: PointerEvent) {
  if (!rootRef.value || maxLen.value < 2 || lastPlotWidth <= 0) return
  const rect = rootRef.value.getBoundingClientRect()
  const relX = event.clientX - rect.left - lastPadLeft
  const clamped = Math.max(0, Math.min(lastPlotWidth, relX))
  const idx = Math.round((clamped / lastPlotWidth) * (maxLen.value - 1))
  if (idx !== hoverIndex.value) {
    hoverIndex.value = idx
    draw()
  }
}

function onKeydown(event: KeyboardEvent) {
  if (maxLen.value < 2) return
  if (event.key === 'ArrowRight') {
    event.preventDefault()
    hoverIndex.value = hoverIndex.value === null ? 0 : Math.min(maxLen.value - 1, hoverIndex.value + 1)
    draw()
  } else if (event.key === 'ArrowLeft') {
    event.preventDefault()
    hoverIndex.value = hoverIndex.value === null ? maxLen.value - 1 : Math.max(0, hoverIndex.value - 1)
    draw()
  } else if (event.key === 'Escape') {
    hoverIndex.value = null
    draw()
  }
}

onMounted(() => {
  resize()
  resizeObs = new ResizeObserver(resize)
  if (rootRef.value) resizeObs.observe(rootRef.value)
  themeObs = new MutationObserver(() => draw())
  themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] })
})

onUnmounted(() => {
  resizeObs?.disconnect()
  themeObs?.disconnect()
})

watch(() => [props.series, props.labels, props.showGrid], draw, { deep: true })
watch(() => props.height, () => requestAnimationFrame(resize))
</script>

<style scoped>
.trend-chart-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.trend-chart-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: var(--app-text-muted);
}

.trend-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  list-style: none;
}

.trend-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--app-text-soft);
}

.trend-legend-swatch {
  display: inline-block;
  width: 14px;
  border-top: 2px solid var(--app-primary);
}

.trend-legend-swatch.dashed {
  border-top-style: dashed;
}

.trend-chart {
  position: relative;
  min-height: 120px;
}

canvas {
  display: block;
}

.empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}

.trend-tooltip {
  position: absolute;
  min-width: 120px;
  padding: 8px 10px;
  background: var(--app-surface-strong);
  border: 1px solid var(--app-border-strong);
  border-radius: var(--app-radius-sm);
  box-shadow: var(--app-shadow-md);
  font-size: 12px;
  color: var(--app-text);
  pointer-events: none;
  z-index: 5;
}

.trend-tooltip-title {
  margin-bottom: 4px;
  color: var(--app-text-soft);
  font-weight: 600;
}

.trend-tooltip-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-variant-numeric: tabular-nums;
}

.trend-tooltip-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}
</style>
