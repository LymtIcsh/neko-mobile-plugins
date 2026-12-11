<template>
  <article class="plugin-mobile-row" :class="{ 'plugin-mobile-row--selected': isSelected }">
    <div class="plugin-mobile-row__summary">
      <button class="plugin-mobile-row__name" type="button" data-testid="plugin-details-button" @click="$emit('click')">{{ displayText.name }}</button>
      <button class="plugin-mobile-row__more" type="button" :aria-label="t('plugins.moreActions')" @click="$emit('contextmenu', $event)">⋯</button>
    </div>
    <div class="plugin-mobile-row__state">
      <span v-if="plugin.runtime_removed">{{ t('plugins.removed') }}</span>
      <StatusIndicator v-else :status="plugin.status || 'stopped'" />
      <PluginAutoStartBadge v-if="!plugin.runtime_removed && plugin.autoStart === true" />
      <span>v{{ plugin.version }}</span>
      <SourceTag :source="plugin.install_source?.source" compact />
    </div>
    <p class="plugin-mobile-row__description">{{ displayText.description || t('common.noData') }}</p>
    <div class="plugin-mobile-row__actions">
      <el-button :loading="busy" @click="toggleRuntime">{{ t(plugin.runtime_removed ? 'plugins.restorePlugin' : plugin.status === 'running' ? 'plugins.stop' : 'plugins.start') }}</el-button>
      <el-button v-if="!plugin.runtime_removed && uiAction" type="primary" plain data-testid="plugin-open-ui" @click="$emit('open-ui', uiAction)">{{ t('plugins.ui.open') }}</el-button>
      <el-button v-else-if="!plugin.runtime_removed" plain @click="$emit('click')">{{ t('plugins.viewDetails') }}</el-button>
    </div>
    <PluginMetricsInline v-if="showMetrics" :plugin-id="plugin.id" :plugin-status="plugin.status || 'stopped'" />
    <SourceDetailRow v-if="showSourceDetail" :install-source="plugin.install_source" />
  </article>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import StatusIndicator from '@/components/common/StatusIndicator.vue'
import PluginAutoStartBadge from './PluginAutoStartBadge.vue'
import SourceTag from './SourceTag.vue'
import SourceDetailRow from './SourceDetailRow.vue'
import PluginMetricsInline from './PluginMetricsInline.vue'
import { usePluginListContextActions } from '@/composables/usePluginListContextActions'
import { resolvePluginDisplayText } from '@/utils/pluginDisplay'
import { isOpenUiNavigationAction } from '@/utils/pluginListActions'
import { formatHttpError } from '@/utils/request'
import type { PluginListAction, PluginMeta } from '@/types/api'

const props = defineProps<{
  plugin: PluginMeta & { status?: string; autoStart?: boolean }
  isSelected?: boolean
  showMetrics?: boolean
  showSourceDetail?: boolean
}>()
defineEmits<{ click: []; 'open-ui': [action: PluginListAction]; contextmenu: [event: MouseEvent] }>()
const { t, locale } = useI18n()
const busy = ref(false)
const { buildActions, executeAction } = usePluginListContextActions()
const displayText = computed(() => resolvePluginDisplayText(props.plugin, locale.value))
const uiAction = computed(() => props.plugin.list_actions?.find(action => isOpenUiNavigationAction(action) && !action.disabled && (!action.requires_running || props.plugin.status === 'running')))
async function toggleRuntime() {
  if (busy.value) return
  const action = buildActions(props.plugin).find(action => action.id === (props.plugin.runtime_removed ? 'restore' : props.plugin.status === 'running' ? 'stop' : 'start'))
  if (!action || action.disabled) return
  busy.value = true
  try { await executeAction(action, props.plugin) }
  catch (error) { ElMessage.error(formatHttpError(error) || t('messages.operationFailed')) }
  finally { busy.value = false }
}
</script>

<style scoped>
.plugin-mobile-row { min-width: 0; padding: 10px 12px; border-bottom: 1px solid var(--surface-border); background: var(--surface-card); }
.plugin-mobile-row--selected { box-shadow: inset 3px 0 var(--el-color-primary); }
.plugin-mobile-row__summary { display: flex; align-items: center; gap: 8px; }
.plugin-mobile-row__name { flex: 1; min-width: 0; padding: 0; border: 0; background: transparent; text-align: left; font-family: inherit; font-weight: 600; font-size: 16px; line-height: 1.4; color: var(--el-text-color-primary); overflow-wrap: anywhere; }
.plugin-mobile-row__more { width: 48px; height: 48px; flex-shrink: 0; padding: 0; border: 0; border-radius: var(--radius-control); background: transparent; font-size: 24px; color: var(--el-text-color-regular); }
.plugin-mobile-row__state { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 12px; color: var(--el-text-color-secondary); }
.plugin-mobile-row__description { margin: 6px 0 8px; display: -webkit-box; -webkit-line-clamp: 1; -webkit-box-orient: vertical; overflow: hidden; font-size: 13px; line-height: 1.5; color: var(--el-text-color-regular); }
.plugin-mobile-row__actions { display: flex; gap: 8px; }
.plugin-mobile-row__actions :deep(.el-button) { flex: 1; margin: 0; font-size: 14px; min-width: 0; }
.plugin-mobile-row :is(button:focus-visible) { outline: 2px solid var(--el-color-primary); outline-offset: 2px; }
</style>
