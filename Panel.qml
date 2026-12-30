import QtQuick
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "."

Item {
  id: root
  property var shell: null
  property var service: null
  property bool opened: false

  function open(payloadJson) {
    let payload = {}
    try { payload = JSON.parse(payloadJson || "{}") || {} } catch (e) {}
    opened = true
    if (service) service.run({action: "snapshot"})
    Qt.callLater(function() {
      if (!root.opened || !registry.item || registry.item.form) return
      registry.item.show(String(payload.id || ""))
      if (payload.new === true) registry.item.start("edit")
      else if (payload.search === true) registry.item.findProblem()
    })
  }
  function close() { opened = false }
  function dismiss() {
    if (shell) shell.hide("fredrik.workarounds")
    else close()
  }

  OverlayWindow {
    shown: root.opened
    WlrLayershell.namespace: "omarchy-workarounds"

    Rectangle {
      anchors.fill: parent
      color: Qt.rgba(0, 0, 0, 0.4)
      MouseArea {
        anchors.fill: parent
        onClicked: registry.item ? registry.item.leave() : root.dismiss()
      }
    }

    BorderSurface {
      anchors.centerIn: parent
      width: Math.max(1, Math.min(Style.space(580), parent.width - 2 * Style.gapsOut))
      height: Math.max(1, Math.min(parent.height - 2 * Style.gapsOut, Style.space(820),
        (registry.item ? registry.item.implicitHeight : 0) + contentTopInset + contentBottomInset))
      padding: Style.spacing.popupPadding
      color: Commons.Color.popups.background
      borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
      radius: Style.cornerRadius

      MouseArea { anchors.fill: parent }
      Loader {
        id: registry
        active: !!root.service
        focus: true
        anchors.fill: parent
        anchors.leftMargin: parent.contentLeftInset
        anchors.rightMargin: parent.contentRightInset
        anchors.topMargin: parent.contentTopInset
        anchors.bottomMargin: parent.contentBottomInset
        sourceComponent: Registry {
          tracker: root.service
          onDismiss: root.dismiss()
        }
      }
    }
  }
}
