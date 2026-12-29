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
  readonly property bool busy: worker.running
  readonly property bool tracking: snapshot.entries.some(e => e.stage !== "resolved")
  readonly property string launcher: (Quickshell.env("XDG_DATA_HOME") || Quickshell.env("HOME") + "/.local/share")
                                     + "/applications/fredrik.workarounds.desktop"
  signal saved(string key)

  function run(request) {
    if (busy) return
    if (request.action !== "snapshot") {
      error = ""
      feedback = ""
    }
    worker.payload = JSON.stringify(request)
    worker.result = ""
    worker.stdinEnabled = true
    worker.running = true
  }

  Component.onCompleted: {
    launcherInstall.running = true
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
    onTriggered: {
      if (root.busy) restart()
      else root.run({action: "snapshot"})
    }
  }

  Timer {
    interval: 1800000
    repeat: true
    running: root.snapshot.daily && root.tracking
    onTriggered: root.run({action: "load"})
  }

  Process {
    id: worker
    property string payload
    property string result
    command: ["/usr/bin/python3", "-B", decodeURIComponent(String(Qt.resolvedUrl("tracker.py")).replace(/^file:\/\//, ""))]
    onStarted: {
      write(payload)
      stdinEnabled = false
    }
    stdout: StdioCollector { waitForEnd: true; onStreamFinished: worker.result = text }
    onExited: function(code) {
      try {
        const reply = JSON.parse(result)
        if (reply.error) {
          root.error = reply.error
          return
        }
        root.snapshot = reply.data
        if (reply.selected) root.saved(reply.selected)
        if (JSON.parse(payload).action === "copy") root.feedback = "copied"
        if (reply.changes > 0) {
          Quickshell.execDetached(["omarchy-notification-send", strings.t("title"),
            strings.t("notification"), "--exec", "omarchy-shell", "shell", "summon", "fredrik.workarounds", "{}"])
        }
      } catch (err) {
        root.error = "localError"
      }
    }
  }
}
