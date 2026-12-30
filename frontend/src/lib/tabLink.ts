const GOODBYE = 4001 // api/lifecycle.py

/** Holds one WebSocket open for as long as this tab exists, so the server can
 *  stop itself once the last tab is gone (api/lifecycle.py). Nothing is sent:
 *  the open connection is the whole signal, so a throttled background tab still
 *  counts. Closing with GOODBYE tells a closed tab from one the browser unloaded
 *  to save memory: Chrome drops the page before its goodbye gets out. The retry
 *  only matters when the server itself went away. */
export function holdTabOpen() {
  const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/tab`
  let socket: WebSocket | null = null
  let retry: number | undefined

  function connect() {
    clearTimeout(retry)
    if (socket && socket.readyState <= WebSocket.OPEN) return
    const opened = new WebSocket(url)
    socket = opened
    opened.onclose = () => {
      if (socket !== opened) return
      socket = null
      clearTimeout(retry)
      retry = window.setTimeout(connect, 2000)
    }
  }

  connect()
  window.addEventListener('pagehide', () => socket?.close(GOODBYE))
  // Coming back from the back/forward cache or a frozen state: reconnect now
  // rather than waiting for a timer the browser may have throttled.
  window.addEventListener('pageshow', connect)
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') connect()
  })
}
