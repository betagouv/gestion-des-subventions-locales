import { Controller } from 'stimulus'

export class RadioNavigate extends Controller {
  static values = { param: String }

  onKeydown (event) {
    if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) {
      this._skipNextChange = true
    }
  }

  navigate (event) {
    if (this._skipNextChange) {
      this._skipNextChange = false
      return
    }
    const url = new URL(window.location.href)
    const value = event.target.value
    if (value) {
      url.searchParams.set(this.paramValue, value)
    } else {
      url.searchParams.delete(this.paramValue)
    }
    window.location.href = url.toString()
  }
}
