import QtQuick
import QtQuick.Controls as Controls
import QtQuick.Layouts
import Quickshell
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Agent.js" as Agent

FocusScope {
  id: root
  required property var tracker
  signal dismiss()
  property string currentId: ""
  property bool editing: false
  property var editingRecord: null
  readonly property var entry: root.tracker.snapshot.entries.find(e => e.id === currentId) || null
  readonly property string problem: root.tracker.error || root.tracker.snapshot.error || ""
  implicitHeight: layout.implicitHeight
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function navigate(key) {
    editing = false
    currentId = key
    root.tracker.error = ""
    root.tracker.feedback = ""
    scroll.contentItem.contentY = 0
    root.forceActiveFocus()
  }
  function back() {
    if (editing) navigate(currentId)
    else if (entry) navigate("")
    else dismiss()
  }
  function edit() {
    const e = entry
    editingRecord = e
    titleField.text = e ? e.title : ""
    notes.value = e ? e.notes : ""
    links.value = e ? e.links.join("\n") : ""
    packages.value = e ? Object.keys(e.packages).map(n => n + (e.packages[n] ? ">=" + e.packages[n] : "")).join(" ") : ""
    form.stage = e ? e.stage : "investigating"
    change.value = e ? e.fix.change : ""
    targets.value = e ? e.fix.targets.join("\n") : ""
    rollback.value = e ? e.fix.rollback : ""
    verify.value = e ? e.fix.verify : ""
    editing = true
    scroll.contentItem.contentY = 0
    titleField.forceActiveFocus()
  }
  function save() {
    root.tracker.run({action: "save", id: currentId, expected: editingRecord, title: titleField.text, stage: form.stage,
      notes: notes.value, links: links.value, packages: packages.value, change: change.value,
      targets: targets.value, rollback: rollback.value, verify: verify.value})
  }
  function askAgent(action) {
    const prompt = Agent.prompt(action, currentId)
    if (!prompt) return
    Quickshell.execDetached(["omarchy-agent-prompt", prompt])
    dismiss()
  }
  function openThread(ref, kind) {
    if (!/^[a-z0-9-]+\/[a-z0-9_.-]+#[1-9][0-9]*$/.test(ref)) return
    Qt.openUrlExternally("https://github.com/" + ref.replace("#", kind === "PullRequest" ? "/pull/" : "/issues/"))
    dismiss()
  }
  Connections {
    target: root.tracker
    function onSaved(key) { if (root.editing) root.navigate(key) }
  }
  Keys.onEscapePressed: back()

  component Label: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.body
    wrapMode: Text.Wrap
    Layout.fillWidth: true
  }
  component Caption: Label {
    color: Commons.Color.muted
    font.pixelSize: Style.font.caption
  }
  component Heading: Label {
    font.bold: true
    color: Commons.Color.accent
    Layout.topMargin: Style.space(6)
  }
  component Action: Button {
    focusable: true
    enabled: !root.tracker.busy
    opacity: enabled ? 1 : 0.5
    fontSize: Style.font.bodySmall
  }
  component Editor: ColumnLayout {
    property alias value: field.text
    property alias hint: field.placeholderText
    property alias label: fieldName.text
    Layout.fillWidth: true
    spacing: Style.space(3)
    Caption { id: fieldName }
    Controls.TextArea {
      id: field
      Layout.fillWidth: true
      Layout.minimumHeight: Style.space(46)
      textFormat: TextEdit.PlainText
      wrapMode: TextEdit.Wrap
      activeFocusOnTab: true
      Keys.onTabPressed: nextItemInFocusChain(true).forceActiveFocus()
      Keys.onBacktabPressed: nextItemInFocusChain(false).forceActiveFocus()
      font.family: Style.font.family
      font.pixelSize: Style.font.bodySmall
      color: Commons.Color.popups.text
      placeholderTextColor: Commons.Color.muted
      padding: Style.space(7)
      background: Rectangle {
        color: "transparent"
        border.color: field.activeFocus ? Commons.Color.accent : Commons.Color.muted
        radius: Style.cornerRadius
      }
      onCursorRectangleChanged: {
        if (!activeFocus || !root.editing) return
        const view = scroll.contentItem
        const y = mapToItem(view.contentItem, 0, cursorRectangle.y).y
        if (y < view.contentY) view.contentY = y
        else if (y + cursorRectangle.height > view.contentY + view.height)
          view.contentY = y + cursorRectangle.height - view.height
      }
    }
  }

  ColumnLayout {
    id: layout
    anchors.fill: parent
    spacing: Style.space(9)
    RowLayout {
      Action {
        visible: root.editing || !!root.entry
        text: strings.t(root.editing ? "cancel" : "back")
        onClicked: root.back()
      }
      Label {
        text: strings.t(root.editing ? "record" : "title")
        font.pixelSize: Style.font.subtitle
        font.bold: true
      }
      Action {
        visible: !root.editing
        text: strings.t(root.tracker.busy ? "checking" : "check")
        onClicked: root.tracker.run({action: "check"})
      }
      Action {
        bordered: true
        text: strings.t(root.editing ? "save" : root.entry ? "edit" : "add")
        onClicked: root.editing ? root.save() : root.edit()
      }
    }
    Label {
      visible: !!root.problem || !!root.tracker.feedback
      text: root.problem || root.tracker.feedback ? strings.t(root.problem || root.tracker.feedback) : ""
      color: root.problem ? Commons.Color.urgent : Commons.Color.accent
      font.pixelSize: Style.font.bodySmall
    }
    PanelSeparator { Layout.fillWidth: true }
    Controls.ScrollView {
      id: scroll
      Layout.fillWidth: true
      Layout.fillHeight: true
      Layout.preferredHeight: body.implicitHeight
      contentWidth: availableWidth
      contentHeight: body.implicitHeight
      clip: true
      ColumnLayout {
        id: body
        width: Math.max(0, scroll.availableWidth - Style.space(10))
        spacing: Style.space(7)
        ColumnLayout {
          visible: !root.entry && !root.editing
          Layout.fillWidth: true
          Action {
            visible: root.tracker.snapshot.entries.length > 0
            text: strings.t("reviewAll")
            onClicked: root.askAgent("reviewAll")
          }
          Caption {
            visible: !root.tracker.snapshot.entries.length
            text: strings.t(root.tracker.busy ? "checking" : "empty")
          }
          Repeater {
            model: root.tracker.snapshot.entries
            delegate: Rectangle {
              id: tile
              required property var modelData
              Layout.fillWidth: true
              implicitHeight: summary.implicitHeight + Style.space(16)
              radius: Style.cornerRadius
              color: Qt.alpha(Commons.Color.accent, hit.containsMouse || activeFocus ? 0.17 : 0.06)
              activeFocusOnTab: true
              Keys.onReturnPressed: root.navigate(modelData.id)
              ColumnLayout {
                id: summary
                anchors.centerIn: parent
                width: parent.width - Style.space(18)
                Label { text: tile.modelData.title; font.bold: true }
                RowLayout {
                  Caption {
                    color: Commons.Color.accent
                    text: strings.t(tile.modelData.stage)
                  }
                  Caption {
                    Layout.fillWidth: false
                    text: tile.modelData.changes.length ? strings.t("updates")
                      : strings.tn("threads", tile.modelData.links.length).arg(Commons.I18n.formatNumber(tile.modelData.links.length))
                  }
                }
              }
              MouseArea {
                id: hit
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: root.navigate(tile.modelData.id)
              }
            }
          }
        }

        ColumnLayout {
          id: detail
          Layout.fillWidth: true
          visible: !!root.entry && !root.editing
          readonly property var record: root.entry || ({title: "", notes: "", stage: "investigating",
            changes: [], links: [], packages: {}, ready: [], fix: {targets: []}})
          Label { text: detail.record.title; font.bold: true }
          Caption { text: strings.t(detail.record.stage) }
          Heading { text: strings.t("askAgent") }
          RowLayout {
            Repeater {
              model: detail.record.stage === "active" ? ["reviewFix", "removal"]
                : detail.record.stage === "resolved" ? ["recurrence"] : ["investigate", "implement"]
              delegate: Action {
                required property string modelData
                text: strings.t(modelData)
                onClicked: root.askAgent(modelData)
              }
            }
          }
          Label { text: detail.record.notes; visible: !!text; font.pixelSize: Style.font.bodySmall }
          RowLayout {
            visible: detail.record.changes.length > 0
            Heading { text: strings.t("updates") }
            Action {
              text: strings.t("read")
              onClicked: root.tracker.run({action: "read", id: root.currentId})
            }
          }
          Repeater {
            model: detail.record.changes
            delegate: Label {
              required property var modelData
              text: strings.t("transition").arg(modelData.subject).arg(strings.t(modelData.state))
              font.pixelSize: Style.font.bodySmall
            }
          }
          RowLayout {
            Heading { text: strings.t("fix") }
            Action {
              text: strings.t("handoff")
              onClicked: root.tracker.run({action: "copy", id: root.currentId})
            }
          }
          Caption { visible: !detail.record.fix.change; text: strings.t("noFix") }
          Caption {
            visible: !!detail.record.fix.appliedAt
            text: visible ? strings.t("appliedAt").arg(new Date(detail.record.fix.appliedAt * 1000)
              .toLocaleString(Qt.locale(Commons.I18n.formatLocale), Locale.ShortFormat)) : ""
          }
          Repeater {
            model: detail.record.fix.change ? ["change", "targets", "original", "rollback", "verify"]
              .filter(key => !!detail.record.fix[key]) : []
            delegate: ColumnLayout {
              required property string modelData
              Layout.fillWidth: true
              Caption { text: strings.t(parent.modelData) }
              Label {
                font.pixelSize: Style.font.bodySmall
                text: parent.modelData === "targets" ? detail.record.fix.targets.join("\n") : detail.record.fix[parent.modelData]
              }
            }
          }
          Caption {
            visible: !!detail.record.resolution
            text: visible ? strings.t("resolvedAt").arg(new Date(detail.record.resolution.at * 1000)
              .toLocaleString(Qt.locale(Commons.I18n.formatLocale), Locale.ShortFormat)) : ""
          }
          Label {
            visible: !!text
            text: detail.record.resolution?.verification || ""
            font.pixelSize: Style.font.bodySmall
          }
          RowLayout {
            visible: detail.record.links.length > 0
            Heading { text: strings.t("upstream") }
            Action {
              text: strings.t("authorize")
              bordered: root.problem === "permission"
              onClicked: {
                Quickshell.execDetached(["omarchy-launch-tui", "gh", "auth", "refresh", "-h", "github.com", "-s", "notifications"])
                root.dismiss()
              }
            }
            Action {
              visible: detail.record.links.some(ref => root.tracker.snapshot.threads[ref]?.subscription !== "SUBSCRIBED")
              text: strings.t("subscribeAll")
              onClicked: root.tracker.run({action: "subscribe", id: root.currentId, enabled: true})
            }
          }
          Repeater {
            model: detail.record.links
            delegate: RowLayout {
              id: threadRow
              required property string modelData
              readonly property var thread: root.tracker.snapshot.threads[modelData] || ({})
              readonly property bool subscribed: thread.subscription === "SUBSCRIBED"
              Layout.fillWidth: true
              ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                Label {
                  text: threadRow.modelData
                  font.pixelSize: Style.font.bodySmall
                  font.underline: linkHit.containsMouse || activeFocus
                  activeFocusOnTab: true
                  Keys.onReturnPressed: root.openThread(threadRow.modelData, threadRow.thread.kind)
                  MouseArea {
                    id: linkHit
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.openThread(threadRow.modelData, threadRow.thread.kind)
                  }
                }
                Caption {
                  text: root.tracker.snapshot.failed.includes(threadRow.modelData) || !threadRow.thread.kind
                    ? strings.t("unavailable") : strings.t("threadState").arg(strings.t(threadRow.thread.kind)).arg(strings.t(threadRow.thread.state))
                }
              }
              Action {
                text: strings.t(threadRow.subscribed ? "unsubscribe" : "subscribe")
                onClicked: root.tracker.run({action: "subscribe", id: root.currentId, ref: threadRow.modelData,
                  enabled: !threadRow.subscribed})
              }
            }
          }
          Heading { visible: Object.keys(detail.record.packages).length > 0; text: strings.t("packages") }
          Repeater {
            model: Object.keys(detail.record.packages)
            delegate: RowLayout {
              id: packageRow
              required property string modelData
              readonly property string target: detail.record.packages[modelData]
              Layout.fillWidth: true
              Label {
                font.pixelSize: Style.font.bodySmall
                text: strings.t("version").arg(packageRow.modelData).arg(root.tracker.snapshot.versions[packageRow.modelData] || strings.t("notInstalled"))
              }
              Caption {
                Layout.fillWidth: false
                text: !packageRow.target ? strings.t("unknownFix") : strings.t(
                detail.record.ready.includes(packageRow.modelData + ">=" + packageRow.target) ? "ready" : "target").arg(packageRow.target)
              }
            }
          }
        }

        ColumnLayout {
          id: form
          property string stage: "investigating"
          visible: root.editing
          Layout.fillWidth: true
          TextField {
            id: titleField
            Layout.fillWidth: true
            maximumLength: 120
            placeholderText: strings.t("problem")
          }
          RowLayout {
            Repeater {
              model: ["investigating", "active", "resolved"]
              delegate: Action {
                required property string modelData
                text: strings.t(modelData)
                selected: form.stage === modelData
                onClicked: form.stage = modelData
              }
            }
          }
          Editor { id: notes; label: strings.t("notes"); hint: strings.t("notesHint") }
          Editor { id: links; label: strings.t("links"); hint: "owner/repo#123" }
          Editor { id: packages; label: strings.t("packageHint"); hint: "omarchy hyprland>=0.57.2-12.1" }
          Heading { text: strings.t("fix") }
          Caption { text: strings.t("fixHint") }
          Editor { id: change; label: strings.t("change"); hint: strings.t("changeHint") }
          Editor { id: targets; label: strings.t("targets"); hint: strings.t("targetsHint") }
          Editor { id: rollback; label: strings.t("rollback"); hint: strings.t("rollbackHint") }
          Editor { id: verify; label: strings.t("verify"); hint: strings.t("verifyHint") }
          Caption { text: strings.t("privacy") }
        }
      }
    }
    RowLayout {
      visible: !root.editing
      Caption {
        text: root.tracker.snapshot.lastCheck ? strings.t("checked").arg(new Date(root.tracker.snapshot.lastCheck * 1000)
          .toLocaleString(Qt.locale(Commons.I18n.formatLocale), Locale.ShortFormat)) : strings.t("notChecked")
      }
      Action {
        text: strings.t(root.tracker.snapshot.daily ? "dailyOn" : "dailyOff")
        selected: root.tracker.snapshot.daily
        onClicked: root.tracker.run({action: "daily", enabled: !root.tracker.snapshot.daily})
      }
    }
  }
}
