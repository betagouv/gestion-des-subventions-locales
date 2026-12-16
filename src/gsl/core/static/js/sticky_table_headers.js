// Sticky table headers: keep the <thead> of `.gsl-projet-table` glued to the
// viewport top while the user scrolls the page vertically. The DSFR
// `fr-table__container` is itself a horizontal scroll context (overflow-x:
// auto), which would normally bound `position: sticky`. Instead, we translate
// the real <thead> with a rAF-coalesced window scroll listener so it tracks
// the viewport without leaving its own overflow box.

const bindings = new WeakMap()

function initStickyTables (root) {
  const scope = root || document
  const tables = scope.querySelectorAll
    ? scope.querySelectorAll('.gsl-projet-table')
    : []
  tables.forEach((el) => {
    const realTable = el.querySelector('.fr-table__content > table')
    const realThead = realTable && realTable.querySelector('thead')
    const container = el.querySelector('.fr-table__container')
    if (!realTable || !realThead || !container) return

    const previous = bindings.get(el)
    if (previous) previous.disconnect()

    const scrollbar = createStickyScrollbar(container)
    el.appendChild(scrollbar.element)

    let raf = 0
    const update = () => {
      const rect = realTable.getBoundingClientRect()
      const theadHeight = realThead.getBoundingClientRect().height
      const offset = -rect.top
      const maxOffset = Math.max(0, rect.height - theadHeight)
      const clamped = Math.max(0, Math.min(offset, maxOffset))
      realThead.style.transform = `translateY(${clamped}px)`
      const theadBottom = realThead.getBoundingClientRect().bottom
      scrollbar.update(offset > 0 && offset < maxOffset, theadBottom)
    }

    const schedule = () => {
      if (raf) return
      raf = window.requestAnimationFrame(() => {
        raf = 0
        update()
      })
    }

    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule, { passive: true })
    const ro = new window.ResizeObserver(schedule)
    ro.observe(realTable)

    const disconnect = () => {
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      ro.disconnect()
      if (raf) {
        window.cancelAnimationFrame(raf)
        raf = 0
      }
      realThead.style.transform = ''
      scrollbar.remove()
    }

    bindings.set(el, { disconnect })
    update()
  })
}

// Horizontal scrollbar mirroring the table container, pinned right below the
// sticky <thead> while the header is stuck, so users don't have to reach the
// native scrollbar at the bottom of a long table. Drawn with a custom track
// and thumb (not a native scrollbar) so macOS overlay scrollbars don't fade it
// out. Decorative duplicate: the native scrollbar stays the accessible one.
function createStickyScrollbar (container) {
  const element = document.createElement('div')
  element.className = 'gsl-table-sticky-scrollbar'
  element.setAttribute('aria-hidden', 'true')
  element.hidden = true
  const thumb = document.createElement('div')
  thumb.className = 'gsl-table-sticky-scrollbar__thumb'
  element.appendChild(thumb)

  const maxScroll = () => container.scrollWidth - container.clientWidth
  const thumbWidth = () =>
    element.clientWidth * container.clientWidth / container.scrollWidth
  const maxThumbLeft = () => element.clientWidth - thumbWidth()

  const syncThumb = () => {
    const max = maxScroll()
    const ratio = max > 0 ? container.scrollLeft / max : 0
    thumb.style.width = `${thumbWidth()}px`
    thumb.style.transform = `translateX(${ratio * maxThumbLeft()}px)`
  }

  const scrollToThumbLeft = (thumbLeft) => {
    const max = maxThumbLeft()
    if (max <= 0) return
    container.scrollLeft = (thumbLeft / max) * maxScroll()
  }

  let dragStartX = 0
  let dragStartThumbLeft = 0
  const onThumbPointerDown = (e) => {
    e.preventDefault()
    e.stopPropagation()
    thumb.setPointerCapture(e.pointerId)
    dragStartX = e.clientX
    dragStartThumbLeft = thumb.getBoundingClientRect().left -
      element.getBoundingClientRect().left
  }
  const onThumbPointerMove = (e) => {
    if (!thumb.hasPointerCapture(e.pointerId)) return
    scrollToThumbLeft(dragStartThumbLeft + e.clientX - dragStartX)
  }
  const onTrackPointerDown = (e) => {
    const x = e.clientX - element.getBoundingClientRect().left
    scrollToThumbLeft(x - thumbWidth() / 2)
  }

  container.addEventListener('scroll', syncThumb, { passive: true })
  thumb.addEventListener('pointerdown', onThumbPointerDown)
  thumb.addEventListener('pointermove', onThumbPointerMove)
  element.addEventListener('pointerdown', onTrackPointerDown)

  const update = (headerIsStuck, top) => {
    const overflows = maxScroll() > 0
    element.hidden = !(headerIsStuck && overflows)
    if (element.hidden) return

    const rect = container.getBoundingClientRect()
    element.style.top = `${top}px`
    element.style.left = `${rect.left}px`
    element.style.width = `${container.clientWidth}px`
    syncThumb()
  }

  const remove = () => {
    container.removeEventListener('scroll', syncThumb)
    element.remove()
  }

  return { element, update, remove }
}

document.body.addEventListener('htmx:afterSwap', (e) => {
  const scope = e.target.closest('.gsl-projet-table') || e.target
  initStickyTables(scope)
})

initStickyTables()
