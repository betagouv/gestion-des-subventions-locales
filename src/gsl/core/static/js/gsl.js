// Close any open status menu when the page (or any scrollable ancestor)
// scrolls — the menu is position:fixed and would otherwise stay in place
// while its trigger scrolls away.
document.addEventListener(
  'scroll',
  () => {
    document
      .querySelectorAll(
        '.gsl-projet-table .gsl-projet-table__status-select .fr-collapse--expanded'
      )
      .forEach((menu) => dsfr(menu).collapse.conceal())
  },
  { capture: true, passive: true }
)

// Pin status menus to their trigger with `position: fixed` so they escape
// the table container's overflow:auto. Flip the menu above its trigger when
// there isn't enough room below in the viewport — otherwise, being
// position:fixed, it would render past the bottom edge with no way to
// scroll down to it.
new window.MutationObserver((mutations) => {
  for (const mutation of mutations) {
    const menu = mutation.target
    if (!menu.classList.contains('fr-collapse')) continue
    if (!menu.closest('.gsl-projet-table .gsl-projet-table__status-select')) continue
    if (menu.classList.contains('fr-collapse--expanded')) {
      const trigger = document.querySelector(`[aria-controls="${menu.id}"]`)
      if (!trigger) continue
      const rect = trigger.getBoundingClientRect()
      const spaceBelow = window.innerHeight - rect.bottom
      const spaceAbove = rect.top
      menu.style.position = 'fixed'
      menu.style.left = `${rect.left}px`
      // `.fr-menu` sets `top: 100%` in the DSFR stylesheet — pin both edges
      // explicitly so the leftover value never fights with `bottom` below
      // (having both non-auto stretches/collapses the box instead of
      // flipping it).
      menu.style.bottom = 'auto'
      menu.style.top = `${rect.bottom}px`

      const menuHeight = menu.getBoundingClientRect().height
      if (menuHeight > spaceBelow && menuHeight < spaceAbove) {
        // Flip above the trigger: the menu's bottom edge lands exactly on
        // the trigger's top, i.e. `bottom` = the space between the
        // trigger's top and the viewport's bottom edge.
        menu.style.top = 'auto'
        menu.style.bottom = `${window.innerHeight - rect.top}px`
      }
    } else {
      menu.style.position = ''
      menu.style.top = ''
      menu.style.bottom = ''
      menu.style.left = ''
    }
  }
}).observe(document.body, {
  attributes: true,
  attributeFilter: ['class'],
  subtree: true
})

// Make notice closable again
document.querySelectorAll('.fr-notice button.fr-btn--close').forEach((elt) => {
  elt.addEventListener('click', (evt) => {
    const notice = elt.parentNode.parentNode.parentNode
    notice.parentNode.removeChild(notice)
  })
})

// Close dropdowns when clicking outside
document.addEventListener('click', function (event) {
  document.querySelectorAll('.gsl-dropdown').forEach((dropdown) => {
    if (!dropdown.contains(event.target)) {
      dropdown.querySelector('.gsl-dropdown-content').style.display = 'none'
    }
  })
})

// Close DSFR dropdowns and other collapse when clicking outside.
// I have the feeling this should not be necessary, and DSFR should handle this itself,
// but we may have a bug introduced by our own JS, or simply the DSFR does not do that
document.addEventListener('click', function (event) {
  document.querySelectorAll('.fr-collapse--expanded').forEach((menu) => {
    if (!menu.contains(event.target)) {
      dsfr(menu).collapse.conceal()
    }
  })
})

// Toggle dropdowns
document.querySelectorAll('.gsl-dropdown button').forEach((button) => {
  button.addEventListener('click', function (event) {
    event.stopPropagation()
    const content = this.nextElementSibling
    if (content) {
      const displayStyle = content.classList.contains(
        'gsl-column-visibility-list'
      )
        ? 'block'
        : 'grid'
      const isOpen = content.style.display === displayStyle
      document.querySelectorAll('.gsl-dropdown-content').forEach((c) => {
        c.style.display = 'none'
      })
      if (!isOpen) {
        content.style.display = displayStyle
      }
    }
  })
})

// Persist column visibility choices in localStorage
document
  .querySelectorAll(
    '.gsl-column-visibility-dropdown[data-table-id]:not([data-server-managed])'
  )
  .forEach((dropdown) => {
    const tableId = dropdown.dataset.tableId
    const storageKey = 'gsl-columns-hidden-' + tableId
    const checkboxes = dropdown.querySelectorAll('input[type="checkbox"]')

    // Restore saved state
    try {
      const saved = JSON.parse(window.localStorage.getItem(storageKey))
      if (saved && typeof saved === 'object' && !Array.isArray(saved)) {
        // New format: object {cssKey: true/false} — only override known columns
        checkboxes.forEach((checkbox) => {
          const cssKey = checkbox.id.replace('toggle-col-', '')
          if (cssKey in saved) {
            checkbox.checked = saved[cssKey]
          }
        })
      } else if (Array.isArray(saved)) {
        // Legacy format: array of hidden column keys — migrate
        saved.forEach((cssKey) => {
          const checkbox = dropdown.querySelector('#toggle-col-' + cssKey)
          if (checkbox) {
            checkbox.checked = false
          }
        })
      }
    } catch (_) {
      // Ignore malformed localStorage data
    }

    // Reset to defaults when form is reset
    const form = dropdown.querySelector('form')
    if (form) {
      form.addEventListener('reset', () => {
        window.localStorage.removeItem(storageKey)
      })
    }

    // Save state on change — store overrides vs HTML defaults
    checkboxes.forEach((checkbox) => {
      checkbox.addEventListener('change', () => {
        const overrides = {}
        checkboxes.forEach((cb) => {
          const cssKey = cb.id.replace('toggle-col-', '')
          overrides[cssKey] = cb.checked
        })
        window.localStorage.setItem(storageKey, JSON.stringify(overrides))
      })
    })
  })

// Export only the columns currently displayed in the table
document.querySelectorAll('.export-btn').forEach((link) => {
  link.addEventListener('click', () => {
    const url = new URL(link.href)
    const form = document.querySelector('.gsl-column-visibility-dropdown form')
    // The link keeps the columns of a previous click.
    url.searchParams.delete('columns')
    new FormData(form).getAll('columns').forEach((key) => {
      url.searchParams.append('columns', key)
    })
    link.href = url
  })
})

// Persist column visibility choices via server (simulation pages)
document
  .querySelectorAll('.gsl-column-visibility-dropdown[data-server-managed]')
  .forEach((dropdown) => {
    const checkboxes = dropdown.querySelectorAll('input[type="checkbox"]')

    // Restore saved state from data attribute
    const saved = JSON.parse(
      document.getElementById('gsl-column-visibility-saved-state').textContent
    )
    if (saved && typeof saved === 'object') {
      checkboxes.forEach((checkbox) => {
        const cssKey = checkbox.id.replace('toggle-col-', '')
        if (cssKey in saved) {
          checkbox.checked = saved[cssKey]
        }
      })
    }

    // On reset: trigger HTMX POST to persist defaults to server
    const form = dropdown.querySelector('form')
    if (form) {
      form.addEventListener('reset', () => {
        setTimeout(() => htmx.trigger(form, 'change'), 0)
      })
    }
  })
