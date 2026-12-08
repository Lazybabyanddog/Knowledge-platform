<script setup lang="ts">
/**
 * 0..max 的最小星级评分：点击第 n 颗星即 n 分，再次点击当前档位归零（支持打 0 分）。
 *
 * 刻意不做 hover 填色预览：el-rate 在指针移到靠左星星时会把其余星星临时显示为未选中，
 * 容易被误读成"后面的星被取消了"，这里只做 hover 放大反馈，选中态只由 modelValue 决定。
 */
import { Star, StarFilled } from '@element-plus/icons-vue'

const props = withDefaults(
  defineProps<{ modelValue: number; max?: number; disabled?: boolean }>(),
  { max: 2, disabled: false },
)

const emit = defineEmits<{ 'update:modelValue': [value: number] }>()

function pick(value: number): void {
  if (props.disabled) return
  // 点击当前最高档那颗星视为取消这一档（2→1、1→0），点其他星直接取该档分
  emit('update:modelValue', value === props.modelValue ? value - 1 : value)
}
</script>

<template>
  <div class="score-rate" role="group" :aria-label="`评分（0-${max} 分）`">
    <button
      v-for="value in max"
      :key="value"
      type="button"
      class="score-rate__star"
      :class="{ 'is-active': value <= modelValue }"
      :disabled="disabled"
      :aria-pressed="modelValue >= value"
      :aria-label="`${value} 分`"
      :title="modelValue === value ? `再次点击取消这一分（变为 ${value - 1} 分）` : `${value} 分`"
      @click="pick(value)"
    >
      <el-icon>
        <StarFilled v-if="value <= modelValue" />
        <Star v-else />
      </el-icon>
    </button>
  </div>
</template>

<style scoped>
.score-rate {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.score-rate__star {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px;
  border: 0;
  border-radius: 4px;
  background: none;
  color: var(--el-text-color-placeholder, #c0c4cc);
  font-size: 20px;
  line-height: 1;
  cursor: pointer;
  transition: transform 0.15s ease, color 0.15s ease;
}

.score-rate__star.is-active {
  color: var(--el-color-warning, #f7ba2a);
}

.score-rate__star:hover:not(:disabled) {
  transform: scale(1.12);
}

.score-rate__star:focus-visible {
  outline: 2px solid var(--el-color-primary, #409eff);
  outline-offset: 1px;
}

.score-rate__star:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
</style>
