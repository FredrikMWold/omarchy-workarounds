pragma Singleton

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
  readonly property bool unread: snapshot.entries.some(e => e.changes.length > 0)
  readonly property bool tracking: snapshot.entries.some(e => e.stage !== "resolved")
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

  Component.onCompleted: run({action: "load"})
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
    stdout: StdioCollector { onStreamFinished: worker.result = text }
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
            strings.t("notification"), "--exec", "omarchy-shell", "fredrik.workarounds", "open"])
        }
      } catch (err) {
        root.error = "localError"
      }
    }
  }
}
