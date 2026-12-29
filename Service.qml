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
  readonly property bool busy: worker.running
  readonly property bool tracking: snapshot.entries.some(e => e.stage !== "resolved")
  readonly property string launcher: (Quickshell.env("XDG_DATA_HOME") || Quickshell.env("HOME") + "/.local/share")
                                     + "/applications/fredrik.workarounds.desktop"
  signal saved(string key)

  function run(request) {
    if (busy) return
    error = ""
    feedback = ""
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
      if (code !== 0) console.warn("Workarounds: could not install the launcher")
    }
  }

  // Reloads destroy services too. Check the live registry, and keep the cleanup
  // self-contained since the plugin directory may already have been removed.
  Component.onDestruction: {
    Quickshell.execDetached(["sh", "-c",
      `omarchy-shell shell listPlugins | jq -e 'type == "array" and all(.[]; .id != "fredrik.workarounds" or .enabled == false)' >/dev/null || exit 0
       [ -f "$1" ] && [ ! -L "$1" ] && grep -Fxq 'X-Fredrik-Workarounds-Managed=true' "$1" && rm -- "$1"`,
      "workarounds-cleanup", root.launcher])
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
