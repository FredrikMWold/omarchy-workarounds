import QtQuick
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "."

BarWidget {
  id: root
  moduleName: "fredrik.workarounds"
  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight
  readonly property bool opened: panel.opened
  readonly property bool popoutSwitchClosing: panel.popoutSwitchClosing
  function open() { panel.open() }
  function close() { panel.close() }
  function closeForPopoutSwitch() { panel.closeForPopoutSwitch() }

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  WidgetButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "󱦣"
    fontSize: Style.font.icon
    active: Tracker.unread || !!Tracker.snapshot.error || !!Tracker.error
    tooltipText: strings.t(Tracker.unread ? "updates" : "title")
    onPressed: function(mouseButton) {
      if (mouseButton === Qt.RightButton) Tracker.run({action: "check"})
      else panel.toggle()
    }
  }

  Panel {
    id: panel
    moduleName: root.moduleName
    ipcTarget: root.moduleName
    bar: root.bar
    KeyboardPanel {
      id: popup
      owner: root
      anchorItem: button
      bar: root.bar
      open: panel.opened
      focusTarget: loadedContent
      contentWidth: fittedContentWidth(Style.space(490))
      contentHeight: fittedContentHeight(loadedContentHeight, Style.space(660))
      content: Registry {
        onDismiss: panel.close()
      }
    }
  }
}
