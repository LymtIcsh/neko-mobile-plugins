import { onBeforeUnmount, onMounted, ref } from 'vue'

/** 手机键盘、缩放后的可见区域；宿主尺寸仍以 CSS 像素传入。 */
export function readMobileViewport() {
  const visual = window.visualViewport
  const host = (window as typeof window & {
    __NEKO_ANDROID_VIEWPORT__?: { width: number; height: number; availableHeight?: number }
  }).__NEKO_ANDROID_VIEWPORT__
  const width = Math.max(1, Math.min(visual?.width || window.innerWidth, host?.width || Infinity))
  const height = Math.max(1, Math.min(visual?.height || window.innerHeight, host?.availableHeight || host?.height || Infinity))
  return { left: visual?.offsetLeft || 0, top: visual?.offsetTop || 0, width, height }
}

export function useMobileViewport() {
  const viewport = ref(readMobileViewport())
  function update() {
    viewport.value = readMobileViewport()
    const style = document.documentElement.style
    for (const [key, value] of Object.entries(viewport.value)) style.setProperty(`--neko-visible-${key}`, `${value}px`)
  }
  onMounted(() => {
    update()
    window.addEventListener('resize', update)
    window.addEventListener('neko:android-viewport', update)
    window.visualViewport?.addEventListener('resize', update)
    window.visualViewport?.addEventListener('scroll', update)
  })
  onBeforeUnmount(() => {
    window.removeEventListener('resize', update)
    window.removeEventListener('neko:android-viewport', update)
    window.visualViewport?.removeEventListener('resize', update)
    window.visualViewport?.removeEventListener('scroll', update)
  })
  return viewport
}
