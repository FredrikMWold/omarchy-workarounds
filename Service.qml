import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons as Commons

Item {
  id: root
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
  property var snapshot: ({ entries: [], threads: {}, versions: {}, failed: [], daily: true })
  property string error: ""
  property string feedback: ""
  readonly property string stateDir: (Quickshell.env("XDG_STATE_HOME") || Quickshell.env("HOME") + "/.local/state")
                                    + "/omarchy/workarounds"
  property var status: ({})
  property var drift: ({})
  property var queue: []
  readonly property bool checking: poll.running
  property bool checkAgain: false
  readonly property string backend: decodeURIComponent(String(Qt.resolvedUrl("tracker.py")).replace(/^file:\/\//, ""))
  // Rereading local files is instant and frequent, so it never shows as work.
  readonly property bool busy: (worker.running && worker.action !== "snapshot") || queue.some(r => r.action !== "snapshot")
  readonly property bool tracking: snapshot.entries.some(e => e.stage !== "resolved")
  readonly property string launcher: (Quickshell.env("XDG_DATA_HOME") || Quickshell.env("HOME") + "/.local/share")
                                     + "/applications/fredrik.workarounds.desktop"
  signal saved(string key)

  function run(request) {
    if (request.action === "check" || request.action === "load") {
      if (poll.running) {
        if (request.action === "check") checkAgain = true
        return
      }
      if (request.action === "check") error = ""
      poll.payload = JSON.stringify({action: request.action, summaryOnly: true})
      poll.result = ""
      poll.stdinEnabled = true
      poll.running = true
      return
    }
    if (request.action !== "snapshot") {
      error = ""
      feedback = ""
    }
    if (worker.running) {
      if (!queue.some(r => JSON.stringify(r) === JSON.stringify(request))) queue = queue.concat([request])
      return
    }
    worker.action = request.action
    worker.payload = JSON.stringify(request)
    worker.result = ""
    worker.stdinEnabled = true
    worker.running = true
  }

  function next() {
    if (worker.running || !queue.length) return
    const request = queue[0]
    queue = queue.slice(1)
    run(request)
  }
  function notify(ids) {
    const updated = snapshot.entries.filter(e => ids.includes(e.id) && e.changes.length)
    if (!updated.length) return
    const one = updated.length === 1 ? updated[0] : null
    Quickshell.execDetached(["omarchy-notification-send", "--app-name", strings.t("title"),
      // A leading dash would be read as one of the command's options.
      one && one.title.replace(/[<>&\x00-\x1f]/g, " ").replace(/^[-\s]+/, "") || strings.t("title"),
      one ? strings.t("status." + (["", "waiting"].includes(status[one.id] || "") ? "updated" : status[one.id]))
        : strings.tn("notification", updated.length).arg(Commons.I18n.formatNumber(updated.length)),
      "--exec", "omarchy-shell", "shell", "summon", "fredrik.workarounds", JSON.stringify(one ? {id: one.id} : {})])
  }

  Component.onCompleted: {
    launcherInstall.running = true
    run({action: "snapshot"})
    run({action: "load"})
  }

  Process {
    id: launcherInstall
    command: ["/usr/bin/python3", "-B", decodeURIComponent(String(Qt.resolvedUrl("launcher.py")).replace(/^file:\/\//, "")), root.launcher]
    onExited: function(code) {
      if (code !== 0) console.warn("Workarounds: could not install launcher or agent files")
    }
  }

  // Reloads destroy services too. Check the live registry, and keep the cleanup
  // self-contained since the plugin directory may already have been removed.
  Component.onDestruction: {
    Quickshell.execDetached(["sh", "-c",
      `omarchy-shell shell listPlugins | jq -e 'type == "array" and all(.[]; .id != "fredrik.workarounds" or .enabled == false)' >/dev/null || exit 0
       remove_owned() {
         [ -f "$1" ] && [ ! -L "$1" ] && grep -Fxq -- "$2" "$1" && rm -- "$1"
       }
       remove_owned "$1" 'X-Fredrik-Workarounds-Managed=true'
       sleep 1
       [ ! -d "$2" ] || exit 0
       remove_owned "$HOME/.local/bin/workarounds" '# Managed by fredrik.workarounds'
       [ ! -L "$HOME/.agents/skills/omarchy-workarounds" ] && remove_owned "$HOME/.agents/skills/omarchy-workarounds/SKILL.md" '<!-- Managed by fredrik.workarounds -->'`,
      "workarounds-cleanup", root.launcher, decodeURIComponent(String(Qt.resolvedUrl(".")).replace(/^file:\/\//, ""))])
  }

  component StateFile: FileView {
    watchChanges: true
    printErrors: false
    onFileChanged: {
      reload()
      syncRegistry.restart()
    }
  }
  StateFile { path: root.stateDir + "/registry.json" }
  StateFile { path: root.stateDir + "/cache.json" }

  Timer {
    id: syncRegistry
    interval: 150
    onTriggered: root.run({action: "snapshot"})
  }

  Timer {
    interval: 1800000
    repeat: true
    running: root.snapshot.daily && root.tracking
    onTriggered: root.run({action: "load"})
  }

  component Backend: Process {
    id: process
    property string payload
    property string result
    command: ["/usr/bin/python3", "-B", root.backend]
    onStarted: {
      write(payload)
      stdinEnabled = false
    }
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: process.result = text }
  }

  Backend {
    id: poll
    onExited: function(code) {
      let updated = []
      try {
        const reply = JSON.parse(result)
        if (reply.error) root.error = reply.error
        else updated = reply.updated || []
      } catch (err) {
        root.error = "localError"
      }
      // A local edit may have completed since the poll started. Only publish
      // snapshots from the ordered local worker.
      if (updated.length) root.run({action: "snapshot", updated: updated})
      else syncRegistry.restart()
      if (root.checkAgain) {
        root.checkAgain = false
        Qt.callLater(() => root.run({action: "check"}))
      }
    }
  }

  Backend {
    id: worker
    property string action
    onExited: function(code) {
      try {
        const reply = JSON.parse(result)
        if (reply.error) {
          root.error = reply.error
          return
        }
        // Replacing equal data would rebuild the open panel for nothing.
        if (JSON.stringify(reply.status) !== JSON.stringify(root.status)) root.status = reply.status
        if (JSON.stringify(reply.drift) !== JSON.stringify(root.drift)) root.drift = reply.drift
        if (JSON.stringify(reply.data) !== JSON.stringify(root.snapshot)) root.snapshot = reply.data
        if (reply.selected) root.saved(reply.selected)
        if (action === "copy") root.feedback = "copied"
        if (action === "snapshot") {
          const updated = JSON.parse(payload).updated
          if (updated?.length) root.notify(updated)
        }
        if (["save", "link", "reopen"].includes(action) && root.snapshot.daily)
          root.run({action: "check"})
      } catch (err) {
        root.error = "localError"
      } finally {
        Qt.callLater(root.next)
      }
    }
  }
}
