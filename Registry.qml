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
  property string form: ""
  property var original: null
  property string pristine: ""
  property var opened: []
  property string lastRow: ""
  property bool archived: false
  property bool investigateAfterSave: false
  property bool restoring: false
  property bool draftEdited: false
  property var roles: ({})
  readonly property var formLinks: links.value.split(/\s+/).map(normalize)
    .filter((ref, i, refs) => /^[a-z0-9-]+\/[a-z0-9_.-]+#[1-9][0-9]*$/.test(ref) && refs.indexOf(ref) === i)
  property real listScroll: 0
  readonly property var entries: root.tracker.snapshot.entries.slice().sort((a, b) => Number(!!b.pinned) - Number(!!a.pinned))
  readonly property var threads: root.tracker.snapshot.threads
  readonly property var entry: entries.find(e => e.id === currentId) || null
  readonly property string problem: root.tracker.error || root.tracker.snapshot.error || ""
  readonly property bool dirty: !!form && JSON.stringify(values()) !== pristine
  readonly property string draftText: form === "edit" ? JSON.stringify(values()) : ""
  readonly property var draft: tracker.snapshot.drafts?.[currentId || "new"]
  readonly property var similar: !form || currentId ? null : entries.find(e => e.stage !== "resolved" &&
    (e.title.toLowerCase() === titleField.text.trim().toLowerCase()
     || links.value.split(/\s+/).some(ref => e.links.includes(normalize(ref)))))
  readonly property color dim: Qt.darker(Commons.Color.popups.text, 1.4)
  implicitHeight: layout.implicitHeight
  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  function statusOf(e) { return root.tracker.status[e.id] || "" }
  function deploymentOf(e) { return root.tracker.deployment[e.id] || "" }
  function groupOf(e) {
    if (e.stage === "resolved") return "resolved"
    if (attention(e)) return "attention"
    if (e.stage === "active" || deploymentOf(e) === "installed") return "active"
    return deploymentOf(e) ? "knownFixes" : "stage.investigating"
  }
  function normalize(value) {
    return value.toLowerCase().replace(/^https:\/\/github\.com\/([^/]+\/[^/]+)\/(?:issues|pull)\/(\d+)\/?(?:[?#].*)?$/, "$1#$2")
  }
  function displayTitle(e) {
    const title = e.links.includes(e.title) && threads[e.title]?.title
    return (e.pinned ? "★ " : "") + (title || e.title)
  }
  // Updates, fixes that may be removable and changed fix files come first.
  function attention(e) {
    return e.changes.length > 0 || ["ready", "modified", "unchecked", "conflict", "trial", "persistence",
      "released", "available", "restart", "bootstrap"].includes(statusOf(e)) ||
      ["failed", "waiting"].includes(tracker.snapshot.activity?.[e.id]?.state)
  }
  function matches(e, query) {
    if (!query) return true
    return [e.title, e.notes, e.research?.summary || "", e.fix.change, ...e.fix.targets, ...e.links, ...(e.persistence || []).map(p => p.resource),
            ...(e.sharedFix || []), ...Object.keys(e.packages), ...e.links.map(ref => threads[ref]?.title || "")]
      .some(value => value.toLowerCase().includes(query))
  }
  function summary(e) {
    const job = tracker.snapshot.activity?.[e.id]
    if (job && job.state !== "done") return strings.t("job." + job.state)
    const status = statusOf(e)
    if (status === "ready" && e.stage === "active") return strings.t("removal")
    if (status === "modified" || status === "unchecked") return strings.t("reviewChanges")
    if (!attention(e) && deploymentOf(e)) return strings.t("deployment." + deploymentOf(e))
    if (!attention(e) && !status && e.stage !== "resolved")
      return strings.t("research." + (e.research?.outcome || "unsearched"))
    if (!attention(e) && !status) return strings.t("stage." + e.stage)
    if (!attention(e) && status === "waiting") return strings.t("waiting")
    return strings.t("status." + (["", "waiting"].includes(status) ? "updated" : status))
  }
  function date(seconds) {
    return new Date(seconds * 1000).toLocaleDateString(Qt.locale(Commons.I18n.formatLocale), Locale.ShortFormat)
  }
  function toggle(section) {
    opened = opened.includes(section) ? opened.filter(s => s !== section) : opened.concat([section])
  }

  function show(id) {
    if (form) return
    search.text = ""
    search.shown = false
    archived = false
    lastRow = ""
    listScroll = 0
    navigate(entries.some(e => e.id === id) ? id : "")
  }
  function navigate(id) {
    if (!form && !entry && id) {
      lastRow = id
      listScroll = scroll.contentY
    }
    form = ""
    currentId = id
    opened = entry && ["modified", "unchecked"].includes(statusOf(entry)) ? ["fix"] : []
    root.tracker.error = ""
    root.tracker.feedback = ""
    scroll.contentY = id ? 0 : listScroll
    Qt.callLater(settle)
  }
  // Nothing is selected when a problem opens, so a repeated Enter can't start an agent.
  function settle() {
    if (form) return
    if (entry) idle.forceActiveFocus()
    else {
      const selected = lastRow && chain().find(item => item.recordId === lastRow)
      if (selected) selected.forceActiveFocus()
      else focusFirst()
    }
  }
  function focusFirst() {
    const first = chain().find(item => within(item, body)) || idle
    first.forceActiveFocus()
  }
  function back() {
    if (form) leaveForm(false)
    else if (entry) navigate("")
    else if (search.shown) {
      search.text = ""
      search.shown = false
      Qt.callLater(focusFirst)
    }
    else dismiss()
  }
  function findProblem() {
    search.shown = true
    search.forceActiveFocus()
    search.selectAll()
  }
  function leave() {
    if (form) leaveForm(true)
    else dismiss()
  }
  function leaveForm(closing) {
    if (dirty) ask("discardConfirm", "discard", () => {
      draftTimer.stop()
      if (form === "edit") tracker.run({action: "draft", id: currentId, values: null})
      form = ""
      if (closing) dismiss()
      else navigate(currentId)
    })
    else if (closing) dismiss()
    else navigate(currentId)
  }
  onDraftTextChanged: {
    if (draftText && !restoring) {
      if (draftText !== pristine) draftEdited = true
      draftTimer.restart()
    }
    else draftTimer.stop()
  }
  Timer {
    id: draftTimer
    interval: 550
    onTriggered: {
      if (root.form !== "edit" || !root.draftEdited) return
      root.tracker.run({action: "draft", id: root.currentId, expected: root.original, values: root.dirty ? root.values() : null})
    }
  }
  function resumeDraft() {
    if (!form) start("edit")
    if (!draft) return
    restoring = true
    const v = draft.values
    original = draft.original
    share.checked = (v.scope || original?.scope) === "shared"
    titleField.text = v.title
    notes.value = v.notes
    links.value = v.links
    roles = v.classification ? JSON.parse(v.classification) : original?.roles || {}
    findings.value = v.summary || ""
    queryField.text = v.search || ""
    fields.showSearch = !!queryField.text
    packages.value = v.packages
    change.value = v.change
    targets.value = v.targets
    rollback.value = v.rollback
    verify.value = v.verify
    fields.fixed = !!(v.change || v.targets || v.verify || v.rollback)
    fields.packaged = fields.fixed || !!v.packages
    restoring = false
    titleField.forceActiveFocus()
  }
  function ask(message, action, accept) {
    confirm.message = strings.t(message)
    confirm.confirmText = strings.t(action)
    confirm.cancelText = strings.t(action === "discard" ? "keepEditing" : "cancel")
    confirm.accept = accept
    confirm.returnTo = root.Window.activeFocusItem
    confirm.selectedIndex = 0
    confirm.opened = true
    confirm.forceActiveFocus()
  }

  function values() {
    return form === "resolve" ? {verification: verification.value, removed: removed.checked}
      : {scope: share.checked ? "shared" : "local", title: titleField.text, notes: notes.value, links: links.value, packages: packages.value,
         summary: findings.value, search: queryField.text, classification: JSON.stringify(roles),
         change: change.value, targets: targets.value, rollback: rollback.value, verify: verify.value}
  }
  function start(kind) {
    investigateAfterSave = false
    const e = entry
    original = e
    if (kind === "resolve") {
      verification.value = ""
      removed.checked = false
    } else {
      share.checked = e?.scope === "shared"
      titleField.text = e ? e.title : ""
      notes.value = e ? e.notes : ""
      links.value = e ? e.links.join("\n") : ""
      roles = e?.roles || {}
      findings.value = ""
      queryField.text = e?.search || ""
      fields.showSearch = !!queryField.text
      packages.value = e ? Object.keys(e.packages).map(n => n + (e.packages[n] ? ">=" + e.packages[n] : "")).join(" ") : ""
      change.value = e ? e.fix.change : ""
      targets.value = e ? e.fix.targets.join("\n") : ""
      rollback.value = e ? e.fix.rollback : ""
      verify.value = e ? e.fix.verify : ""
      fields.packaged = !!packages.value || !!change.value
      fields.fixed = !!change.value
    }
    root.tracker.error = ""
    form = kind
    pristine = JSON.stringify(values())
    draftEdited = false
    scroll.contentY = 0
    if (kind === "resolve") verification.focusField()
    else titleField.forceActiveFocus()
  }
  function save(investigate = false, distinct = false, confirmed = false) {
    if (root.tracker.busy) return
    if (similar && !distinct) {
      ask("duplicate", "saveAnyway", () => save(investigate, true))
      return
    }
    if (form === "edit" && original?.scope === "shared" && !share.checked && !confirmed) {
      ask("unshareConfirm", "unshare", () => save(investigate, distinct, true))
      return
    }
    draftTimer.stop()
    investigateAfterSave = investigate
    if (form === "resolve") {
      send("resolve", values())
      return
    }
    const v = values()
    v.roles = {}
    for (const ref of formLinks) if (roles[ref]) v.roles[ref] = roles[ref]
    delete v.classification
    root.tracker.run(Object.assign(v, {action: "save", id: currentId, expected: original, allowDuplicate: distinct,
      stage: original?.stage === "resolved" ? "resolved" : fields.hasFix ? "active" : "investigating"}))
  }
  function send(action, extra) {
    root.tracker.run(Object.assign({action: action, id: currentId, expected: form ? original : entry}, extra || {}))
  }
  function askAgent(action) {
    const prompt = Agent.prompt(action, currentId)
    if (!prompt) return
    if (currentId && tracker.snapshot.activity?.[currentId]?.state === "running") return
    if (currentId) tracker.run({action: "report", id: currentId, task: action, state: "running", note: ""})
    Quickshell.execDetached(["omarchy-agent-prompt", prompt])
    dismiss()
  }
  function openThread(ref, kind) {
    if (!/^[a-z0-9-]+\/[a-z0-9_.-]+#[1-9][0-9]*$/.test(ref)) return
    Qt.openUrlExternally("https://github.com/" + ref.replace("#", kind === "PullRequest" ? "/pull/" : "/issues/"))
    dismiss()
  }

  function within(item, ancestor) {
    for (let at = item; at; at = at.parent) if (at === ancestor) return true
    return false
  }
  function chain() {
    const found = []
    let item = root
    for (let i = 0; i < 400; i++) {
      item = item.nextItemInFocusChain(true)
      if (!item || found.includes(item)) break
      if (item !== root && within(item, layout)) found.push(item)
    }
    return found
  }
  function stops() {
    return chain().sort((a, b) => {
      const p = a.mapToItem(root, 0, a.height / 2), q = b.mapToItem(root, 0, b.height / 2)
      return Math.abs(p.y - q.y) > 4 ? p.y - q.y : p.x - q.x
    })
  }
  // Up and down move between rows, left and right within one.
  function move(dx, dy) {
    const all = stops(), at = all.indexOf(root.Window.activeFocusItem)
    if (at < 0) {
      if (dx < 0 && entry) back()
      else focusFirst()
      return
    }
    const row = item => item.mapToItem(root, 0, item.height / 2).y
    const level = (a, b) => Math.abs(row(a) - row(b)) < Math.max(a.height, b.height) / 2
    const same = item => level(item, all[at])
    let next = null
    if (dx) next = all[at + dx] && same(all[at + dx]) ? all[at + dx] : null
    else if (dy > 0) next = all.find((item, i) => i > at && !same(item))
    else {
      const above = all.slice(0, at).filter(item => !same(item))
      next = above.length ? above.find(item => level(item, above[above.length - 1])) : null
    }
    if (next) next.forceActiveFocus()
    else if (dx < 0 && entry) back()
  }
  function reveal(item) {
    if (!item || !within(item, body)) return
    const y = item.mapToItem(body, 0, 0).y
    if (y < scroll.contentY) scroll.contentY = y
    else if (y + item.height > scroll.contentY + scroll.height)
      scroll.contentY = Math.min(y, y + item.height - scroll.height)
  }
  readonly property var focused: root.Window.activeFocusItem
  property int place: -1
  onFocusedChanged: {
    reveal(focused)
    if (focused?.recordId) lastRow = focused.recordId
    const at = chain().indexOf(focused)
    if (at >= 0 || focused === idle) place = at
  }
  // New data rebuilds the rows, which would otherwise lose the selected one.
  function restore() {
    if (form || confirm.opened || place < 0) return
    const all = chain()
    if (all.length && !all.includes(root.Window.activeFocusItem))
      (all.find(item => item.recordId === lastRow) || all[Math.min(place, all.length - 1)]).forceActiveFocus()
  }

  Connections {
    target: root.tracker
    function onSaved(id) {
      if (!root.form) return
      const launch = root.investigateAfterSave
      root.navigate(id)
      if (launch) root.askAgent("investigate")
    }
    function onErrorChanged() {
      if (root.tracker.error && root.form === "edit" && root.dirty && root.tracker.error !== "stale")
        draftTimer.restart()
    }
    function onSnapshotChanged() { Qt.callLater(root.restore) }
  }
  Keys.onPressed: event => {
    if (event.key === Qt.Key_Escape) back()
    else if (form && event.modifiers & Qt.ControlModifier && [Qt.Key_Return, Qt.Key_Enter].includes(event.key)) save()
    else if (search.activeFocus && event.key === Qt.Key_Down) focusFirst()
    else if (search.activeFocus) return
    else if (form || event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)) return
    else if (!entry && event.text === "/") findProblem()
    else if (!entry && event.text === "n") start("edit")
    else if (entry && event.text === "e") start("edit")
    else if (event.text === "r" && !tracker.checking) tracker.run({action: "check"})
    else if (event.key === Qt.Key_Down || event.text === "j") move(0, 1)
    else if (event.key === Qt.Key_Up || event.text === "k") move(0, -1)
    else {
      const key = Util.readingKey(event, true)
      if (key === Qt.Key_Right) move(1, 0)
      else if (key === Qt.Key_Left) move(-1, 0)
      else return
    }
    event.accepted = true
  }

  component Label: Text {
    textFormat: Text.PlainText
    color: Commons.Color.popups.text
    font.family: Style.font.family
    font.pixelSize: Style.font.bodySmall
    wrapMode: Text.Wrap
    Layout.fillWidth: true
  }
  component Caption: Label {
    color: root.dim
    font.pixelSize: Style.font.caption
  }
  component Action: Button {
    focusable: true
    foreground: Commons.Color.popups.text
    fontSize: Style.font.bodySmall
  }
  component IconAction: Action {
    horizontalPadding: Style.space(7)
    verticalPadding: Style.space(5)
  }
  component Section: ColumnLayout {
    id: section
    required property string name
    property string note: ""
    default property alias content: inner.data
    readonly property bool open: root.opened.includes(name)
    Layout.fillWidth: true
    spacing: Style.space(6)
    Rectangle {
      Layout.fillWidth: true
      implicitHeight: heading.implicitHeight + Style.space(12)
      radius: Style.cornerRadius
      color: Qt.alpha(Commons.Color.accent, sectionHit.containsMouse || activeFocus ? 0.12 : 0)
      activeFocusOnTab: true
      Keys.onReturnPressed: root.toggle(section.name)
      Keys.onSpacePressed: root.toggle(section.name)
      RowLayout {
        id: heading
        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter }
        anchors.rightMargin: Style.space(8)
        spacing: Style.space(6)
        Label {
          Layout.fillWidth: false
          color: root.dim
          text: section.open ? "\u{F0140}" : Commons.I18n.rightToLeft ? "\u{F0141}" : "\u{F0142}"
        }
        Label { text: strings.t(section.name) }
        Caption { Layout.fillWidth: false; text: section.note }
      }
      MouseArea {
        id: sectionHit
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: root.toggle(section.name)
      }
    }
    ColumnLayout {
      id: inner
      visible: section.open
      Layout.fillWidth: true
      Layout.leftMargin: Style.space(20)
      Layout.bottomMargin: Style.space(6)
      spacing: Style.space(8)
    }
  }
  component Field: ColumnLayout {
    property alias value: field.text
    property alias hint: field.placeholderText
    property alias label: fieldName.text
    function focusField() { field.forceActiveFocus() }
    Layout.fillWidth: true
    spacing: Style.space(3)
    Caption { id: fieldName }
    Controls.TextArea {
      id: field
      Layout.fillWidth: true
      textFormat: TextEdit.PlainText
      wrapMode: TextEdit.Wrap
      activeFocusOnTab: true
      Keys.onPressed: event => {
        if (event.modifiers & Qt.ControlModifier && [Qt.Key_Return, Qt.Key_Enter].includes(event.key)) {
          event.accepted = true
          root.save()
        }
      }
      Keys.onTabPressed: nextItemInFocusChain(true).forceActiveFocus()
      Keys.onBacktabPressed: nextItemInFocusChain(false).forceActiveFocus()
      font.family: Style.font.family
      font.pixelSize: Style.font.bodySmall
      color: Commons.Color.popups.text
      placeholderTextColor: root.dim
      padding: Style.space(7)
      background: Rectangle {
        color: "transparent"
        border.color: field.activeFocus ? Commons.Color.accent : Commons.Color.muted
        radius: Style.cornerRadius
      }
      onCursorRectangleChanged: {
        if (!activeFocus) return
        const y = mapToItem(body, 0, cursorRectangle.y).y
        if (y < scroll.contentY) scroll.contentY = y
        else if (y + cursorRectangle.height > scroll.contentY + scroll.height)
          scroll.contentY = y + cursorRectangle.height - scroll.height
      }
    }
  }
  component Row: Rectangle {
    id: tile
    required property var modelData
    readonly property string recordId: modelData.id
    readonly property bool urgent: root.attention(modelData)
    Layout.fillWidth: true
    implicitHeight: line.implicitHeight + Style.space(18)
    radius: Style.cornerRadius
    color: Qt.alpha(Commons.Color.accent, hit.containsMouse || activeFocus ? 0.17 : 0.06)
    activeFocusOnTab: true
    Keys.onReturnPressed: root.navigate(modelData.id)
    Keys.onSpacePressed: root.navigate(modelData.id)
    RowLayout {
      id: line
      anchors.centerIn: parent
      width: parent.width - Style.space(20)
      spacing: Style.space(12)
      Label {
        text: root.displayTitle(tile.modelData)
        font.pixelSize: Style.font.body
        color: tile.modelData.stage === "resolved" ? root.dim : Commons.Color.popups.text
        maximumLineCount: 2
        elide: Text.ElideRight
      }
      Caption {
        Layout.fillWidth: false
        color: tile.urgent ? Commons.Color.accent : root.dim
        font.bold: tile.urgent
        text: tile.modelData.scope === "shared" ? strings.t("sharedStatus").arg(root.summary(tile.modelData)) : root.summary(tile.modelData)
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

  Item { id: idle; focus: true }

  ColumnLayout {
    id: layout
    anchors.fill: parent
    spacing: Style.space(10)
    RowLayout {
      spacing: Style.space(4)
      IconAction {
        visible: !!root.form || !!root.entry
        iconText: Commons.I18n.rightToLeft ? "\u{F0142}" : "\u{F0141}"
        tooltipText: strings.t(root.form ? "cancel" : "back")
        onClicked: root.back()
      }
      Label {
        text: root.form === "resolve" ? strings.t("resolve")
          : root.form ? strings.t(root.original ? "edit" : "newRecord")
          : root.entry ? root.displayTitle(root.entry) : strings.t("title")
        font.pixelSize: Style.font.subtitle
        font.bold: true
      }
      IconAction {
        visible: !root.form && !root.entry && root.entries.length > 0
        iconText: "\u{F0349}"
        selected: search.shown
        tooltipText: strings.t("search")
        onClicked: search.shown ? root.back() : root.findProblem()
      }
      IconAction {
        visible: !root.form && root.entries.length > 0
        iconText: "\u{F0450}"
        enabled: !root.tracker.checking
        iconSpinning: root.tracker.checking
        tooltipText: strings.t("check")
        onClicked: root.tracker.run({action: "check"})
      }
      IconAction {
        visible: !root.form && !root.entry
        iconText: "\u{F0415}"
        tooltipText: strings.t("add")
        onClicked: root.start("edit")
      }
      IconAction {
        visible: !root.form && !!root.entry
        iconText: "\u{F03EB}"
        tooltipText: strings.t("edit")
        onClicked: root.start("edit")
      }
      IconAction {
        visible: !root.form && !!root.entry
        iconText: "\u{F01D8}"
        tooltipText: strings.t("more")
        selected: root.opened.includes("menu")
        onClicked: root.toggle("menu")
      }
      Action {
        visible: root.form === "edit" && root.original?.stage !== "resolved" && (!fields.hasFix || root.original?.stage === "active")
        enabled: !root.tracker.busy
        text: strings.t("saveInvestigate")
        tooltipText: strings.t("investigateTip")
        onClicked: root.save(true)
      }
      Action {
        visible: !!root.form
        enabled: !root.tracker.busy
        opacity: enabled ? 1 : 0.5
        bordered: true
        text: strings.t(root.tracker.busy ? "saving" : root.form === "resolve" ? "resolve" : "save")
        onClicked: root.save()
      }
    }
    TextField {
      id: search
      property bool shown: false
      visible: !root.form && !root.entry && shown
      Layout.fillWidth: true
      placeholderText: strings.t("search")
      onTextChanged: {
        root.archived = !!text.trim()
        scroll.contentY = 0
      }
      onAccepted: if (list.filtered.length) root.navigate(list.filtered[0].id)
    }
    Flow {
      visible: !root.form && !!root.entry && root.opened.includes("menu")
      Layout.fillWidth: true
      layoutDirection: Qt.RightToLeft
      spacing: Style.space(4)
      Action {
        text: strings.t(root.entry?.pinned ? "unpin" : "pin")
        onClicked: root.send("pin")
      }
      Action {
        visible: root.entry?.stage === "investigating"
        text: strings.t("adopt")
        tooltipText: strings.t("adoptTip")
        onClicked: root.askAgent("adopt")
      }
      Action {
        text: strings.t(root.entry?.stage === "resolved" ? "reopen" : "resolve")
        onClicked: root.entry.stage === "resolved" ? root.send("reopen") : root.start("resolve")
      }
      Action {
        text: strings.t(root.tracker.feedback === "copied" ? "copied" : "handoff")
        onClicked: root.tracker.run({action: "copy", id: root.currentId})
      }
      Action {
        text: strings.t("diagnostic")
        onClicked: root.send("diagnostic")
      }
      Action {
        visible: root.entry?.stage !== "active"
        text: strings.t("delete")
        foreground: Commons.Color.urgent
        onClicked: root.ask(root.entry?.scope === "shared" ? "deleteSharedConfirm" : "deleteConfirm", "delete", () => {
          root.send("delete")
          root.navigate("")
        })
      }
    }
    RowLayout {
      visible: !!root.problem
      Label {
        text: root.problem ? strings.t(root.problem) : ""
        color: Commons.Color.urgent
      }
      Action {
        visible: root.problem === "permission"
        bordered: true
        text: strings.t("authorize")
        onClicked: {
          Quickshell.execDetached(["omarchy-launch-tui", "gh", "auth", "refresh", "-h", "github.com", "-s", "notifications"])
          root.dismiss()
        }
      }
    }
    Flickable {
      id: scroll
      Layout.fillWidth: true
      Layout.fillHeight: true
      Layout.preferredHeight: body.implicitHeight
      contentWidth: width
      contentHeight: body.implicitHeight
      boundsBehavior: Flickable.StopAtBounds
      clip: true
      WheelScroll { flickable: scroll }
      Controls.ScrollBar.vertical: Controls.ScrollBar {
        policy: scroll.contentHeight > scroll.height + 1 ? Controls.ScrollBar.AlwaysOn : Controls.ScrollBar.AlwaysOff
      }
      ColumnLayout {
        id: body
        width: scroll.width - (scroll.contentHeight > scroll.height + 1 ? Style.space(12) : 0)

        ColumnLayout {
          id: list
          visible: !root.entry && !root.form
          readonly property string query: search.text.trim().toLowerCase()
          readonly property var matching: root.entries.filter(e => root.matches(e, query))
          readonly property var resolved: matching.filter(e => e.stage === "resolved")
          readonly property var groups: [
            {name: "attention", rows: matching.filter(e => root.groupOf(e) === "attention")},
            {name: "active", rows: matching.filter(e => root.groupOf(e) === "active")},
            {name: "knownFixes", rows: matching.filter(e => root.groupOf(e) === "knownFixes")},
            {name: "stage.investigating", rows: matching.filter(e => root.groupOf(e) === "stage.investigating")}
          ]
          readonly property var filtered: groups.reduce((rows, group) => rows.concat(group.rows), []).concat(resolved)
          Layout.fillWidth: true
          spacing: Style.space(6)
          Action {
            visible: !!root.draft
            text: strings.t("resumeDraft")
            onClicked: root.resumeDraft()
          }
          Action {
            visible: !!root.tracker.snapshot.deleted
            text: strings.t("undo")
            onClicked: root.tracker.run({action: "undo"})
          }
          Caption {
            visible: !list.matching.length
            Layout.topMargin: Style.space(12)
            Layout.bottomMargin: Style.space(12)
            horizontalAlignment: Text.AlignHCenter
            text: strings.t(list.query ? "noMatch" : "empty")
          }
          Repeater {
            model: list.groups
            delegate: ColumnLayout {
              id: group
              required property var modelData
              visible: modelData.rows.length > 0
              Layout.fillWidth: true
              spacing: Style.space(5)
              Caption {
                Layout.topMargin: Style.space(5)
                text: strings.t(group.modelData.name)
                color: group.modelData.name === "attention" ? Commons.Color.accent : root.dim
                font.bold: true
              }
              Repeater {
                model: group.modelData.rows
                delegate: Row {}
              }
            }
          }
          Action {
            visible: list.resolved.length > 0
            foreground: root.dim
            fontSize: Style.font.caption
            text: strings.t("resolvedCount").arg(Commons.I18n.formatNumber(list.resolved.length))
            iconText: root.archived ? "\u{F0140}" : Commons.I18n.rightToLeft ? "\u{F0141}" : "\u{F0142}"
            iconSize: Style.font.bodySmall
            onClicked: root.archived = !root.archived
          }
          Repeater {
            model: root.archived ? list.resolved : []
            delegate: Row {}
          }
        }

        ColumnLayout {
          id: detail
          Layout.fillWidth: true
          visible: !!root.entry && !root.form
          spacing: Style.space(8)
          readonly property var record: root.entry || ({id: "", title: "", notes: "", stage: "investigating",
            changes: [], links: [], packages: {}, ready: [], fix: {change: "", targets: []}})
          readonly property string status: root.statusOf(record)
          readonly property string deployment: root.deploymentOf(record)
          readonly property string stageLabel: deployment && record.stage !== "active"
            ? strings.t("deployment." + deployment) : strings.t("stage." + record.stage)
          readonly property var job: root.tracker.snapshot.activity?.[record.id]
          readonly property var owners: root.tracker.managed[record.id] || []
          readonly property var overlaps: root.tracker.conflicts[record.id] || []
          readonly property bool snoozed: record.snooze === -1 || record.snooze > Date.now() / 1000
          readonly property var actions: {
            if (record.stage === "resolved") return ["recurrence"]
            if (record.trial) return ["verify", "restore"]
            if (deployment === "bootstrap") return []
            if (deployment && record.stage !== "active") return deployment === "installed" ? ["adopt"] : []
            if (["merged", "released"].includes(status) && !Object.values(record.packages).some(v => !!v))
              return ["release", record.stage === "active" ? "reviewFix" : "investigate"]
            if (record.stage === "active")
              return status === "ready" ? ["removal", "reviewFix"] : ["reviewFix", "removal"]
            return ["investigate", "implement"]
          }
          readonly property var files: root.tracker.drift[record.id] || ({})
          readonly property var suggestions: record.links.reduce((items, ref) => {
            for (const pr of root.threads[ref]?.related || [])
              if (!record.links.includes(pr) && !items.includes(pr)) items.push(pr)
            return items
          }, [])
          readonly property var matches: Object.keys(record.discovery?.matches || {}).filter(ref =>
            !record.links.includes(ref) && !suggestions.includes(ref))
          readonly property string outcome: record.research?.outcome || "unsearched"
          readonly property var history: (record.history || []).filter(h => h.fix?.change || h.resolution || h.restored || h.investigation)
          Caption { text: strings.t(detail.record.scope === "shared" ? "sharedInvestigation" : "thisComputer") }
          Label {
            color: root.attention(detail.record) ? Commons.Color.accent : root.dim
            text: detail.record.trial ? strings.t("status.trial")
              : detail.status === "bootstrap" ? strings.t("status.bootstrap")
              : detail.status ? strings.t("statusLine").arg(detail.stageLabel).arg(strings.t("status." + detail.status))
              : detail.stageLabel
          }
          Label {
            visible: detail.deployment === "bootstrap" || detail.deployment === "unknown"
            text: detail.deployment === "bootstrap" ? strings.t("bootstrapHint") : strings.t("checkMiseHint")
          }
          Caption {
            visible: detail.overlaps.length > 0
            text: strings.t("overlap").arg(detail.overlaps.join(", "))
            color: Commons.Color.urgent
          }
          Label {
            visible: !!detail.record.trial
            text: detail.record.trial?.note || ""
          }
          ColumnLayout {
            visible: !!detail.job
            Layout.fillWidth: true
            RowLayout {
              Caption {
                text: detail.job ? strings.t("job." + detail.job.state) : ""
                color: Commons.Color.accent
              }
              Action {
                text: strings.t("read")
                onClicked: root.send("report", {state: "dismiss"})
              }
            }
            Label {
              visible: !!text
              text: detail.job?.persistenceRequired ? strings.t("persistenceRequired") : detail.job?.note || ""
              maximumLineCount: root.opened.includes("report") ? 200 : 3
              elide: Text.ElideRight
              id: agentReport
            }
            Action {
              visible: agentReport.truncated || root.opened.includes("report")
              text: strings.t(root.opened.includes("report") ? "less" : "more")
              onClicked: root.toggle("report")
            }
          }
          Action {
            visible: !!root.draft
            text: strings.t("resumeDraft")
            onClicked: root.resumeDraft()
          }
          ColumnLayout {
            visible: detail.record.changes.length > 0
            Layout.fillWidth: true
            spacing: Style.space(2)
            RowLayout {
              Caption { text: strings.t("updates") }
              Action {
                text: strings.t("read")
                fontSize: Style.font.caption
                onClicked: root.tracker.run({action: "read", id: root.currentId})
              }
            }
            Repeater {
              model: detail.record.changes
              delegate: Label {
                required property var modelData
                text: strings.t("transition").arg(modelData.subject).arg(strings.t(
                  ["missing", "unavailable", "modified"].includes(modelData.state) ? "file." + modelData.state : modelData.state))
              }
            }
          }
          ColumnLayout {
            visible: !!detail.record.notes
            Layout.fillWidth: true
            spacing: Style.space(2)
            Caption { text: strings.t("known") }
            Label {
              id: known
              text: detail.record.notes
              maximumLineCount: root.opened.includes("notes") ? 10000 : 3
              elide: Text.ElideRight
            }
            Action {
              visible: known.truncated || root.opened.includes("notes")
              text: strings.t(root.opened.includes("notes") ? "less" : "more")
              foreground: root.dim
              fontSize: Style.font.caption
              horizontalPadding: Style.space(6)
              verticalPadding: Style.space(3)
              Layout.leftMargin: -Style.space(7)
              onClicked: root.toggle("notes")
            }
          }
          ColumnLayout {
            visible: !!detail.record.resolution?.verification
            Layout.fillWidth: true
            spacing: Style.space(2)
            Caption { text: strings.t("resolution") }
            Label { visible: !!text; text: detail.record.resolution?.trial?.note || "" }
            Label { text: detail.record.resolution?.verification || "" }
          }
          RowLayout {
            visible: detail.record.stage !== "resolved"
            Layout.fillWidth: true
            Caption {
              color: ["unsearched", "incomplete"].includes(detail.outcome) ? Commons.Color.accent : root.dim
              text: detail.record.research
                ? strings.t("statusLine").arg(strings.t("research." + detail.outcome)).arg(root.date(detail.record.research.at))
                : strings.t("research.unsearched")
            }
            Action {
              visible: !detail.actions.includes("investigate")
              enabled: detail.job?.state !== "running"
              text: strings.t(detail.record.research ? "investigateMore" : "investigate")
              tooltipText: strings.t("investigateTip")
              onClicked: root.askAgent("investigate")
            }
          }
          RowLayout {
            Layout.topMargin: Style.space(4)
            Layout.bottomMargin: Style.space(4)
            spacing: Style.space(8)
            Repeater {
              model: detail.actions
              delegate: Action {
                required property string modelData
                required property int index
                enabled: detail.job?.state !== "running"
                opacity: enabled ? 1 : 0.5
                bordered: index === 0
                iconText: "\u{F06A9}"
                iconSize: Style.font.body
                text: strings.t(modelData === "investigate" && detail.record.notes ? "investigateMore" : modelData)
                tooltipText: strings.t(modelData + "Tip")
                onClicked: root.askAgent(modelData)
              }
            }
          }
          Section {
            name: "ownership"
            visible: detail.record.stage === "active" || (detail.record.stage !== "resolved" && detail.owners.length > 0)
            note: detail.owners.length ? strings.t("mise").arg(detail.owners.map(p => p.resource.split(":")[0])
              .filter((name, i, all) => all.indexOf(name) === i).join(", "))
              : detail.record.localOnlyReason ? strings.t("thisComputer") : strings.t("localOnly")
            Label { visible: !!text; text: detail.record.localOnlyReason || "" }
            Repeater {
              model: detail.owners
              delegate: ColumnLayout {
                id: ownerRow
                required property var modelData
                Layout.fillWidth: true
                spacing: 0
                Label { text: ownerRow.modelData.resource }
                Caption {
                  text: [strings.t("owner." + ownerRow.modelData.state),
                    ownerRow.modelData.package && root.tracker.snapshot.versions[ownerRow.modelData.package]].filter(Boolean).join("  ")
                }
              }
            }
            Action {
              visible: detail.record.stage === "active"
              text: strings.t("persist")
              onClicked: root.askAgent("persist")
            }
          }
          Section {
            name: "preview"
            visible: detail.record.stage === "active"
            note: detail.overlaps.length ? strings.t("status.conflict") : ""
            Label { text: detail.record.fix.rollback || "" }
            Caption { text: strings.t("verify") }
            Label { text: detail.record.fix.verify || "" }
            Caption { text: strings.t("approval") }
            Action {
              visible: !detail.record.trial
              text: strings.t("disable")
              onClicked: root.askAgent("disable")
            }
          }
          Section {
            name: "fix"
            visible: !!detail.record.fix.change
            note: Object.keys(detail.files).length
              ? strings.t("intact").arg(Commons.I18n.formatNumber(Object.values(detail.files).filter(s => s === "unchanged").length))
                    .arg(Commons.I18n.formatNumber(detail.record.fix.targets.length))
              : detail.record.fix.appliedAt ? root.date(detail.record.fix.appliedAt) : ""
            Repeater {
              model: ["change", "targets", "original", "rollback", "verify"].filter(key => String(detail.record.fix[key] || "") !== "")
              delegate: ColumnLayout {
                id: part
                required property string modelData
                Layout.fillWidth: true
                spacing: 0
                Caption { text: strings.t(part.modelData) }
                Label {
                  visible: part.modelData !== "targets"
                  text: visible ? detail.record.fix[part.modelData] || "" : ""
                }
                Repeater {
                  model: part.modelData === "targets" ? detail.record.fix.targets : []
                  delegate: ColumnLayout {
                    required property string modelData
                    readonly property string health: detail.files[modelData] || ""
                    readonly property string commit: detail.record.fix.patches?.[modelData]?.commit || ""
                    Layout.fillWidth: true
                    spacing: 0
                    Label { text: parent.modelData }
                    Caption {
                      visible: !!parent.health || !!parent.commit
                      color: parent.health && parent.health !== "unchanged" ? Commons.Color.urgent : root.dim
                      text: [parent.commit.slice(0, 9), parent.health ? strings.t("file." + parent.health) : ""].filter(Boolean).join("  ")
                    }
                  }
                }
              }
            }
          }
          Repeater {
            model: detail.record.stage !== "resolved" ? detail.suggestions : []
            delegate: RowLayout {
              id: suggestion
              required property string modelData
              Layout.fillWidth: true
              Caption { text: strings.t("suggestion").arg(suggestion.modelData) }
              Action {
                text: strings.t("track")
                onClicked: root.send("link", {ref: suggestion.modelData})
              }
            }
          }
          Section {
            name: "upstream"
            visible: detail.record.stage !== "resolved" || !!detail.record.research || detail.record.links.length > 0 || Object.keys(detail.record.packages).length > 0
            readonly property int openThreads: detail.record.links.filter(ref => root.threads[ref]?.state === "OPEN").length
            note: !detail.record.links.length ? ""
              : openThreads === detail.record.links.length ? strings.t("openCount").arg(Commons.I18n.formatNumber(openThreads))
              : strings.t("openOf").arg(Commons.I18n.formatNumber(openThreads)).arg(Commons.I18n.formatNumber(detail.record.links.length))
            Label {
              visible: !!text
              text: detail.record.research?.summary || ""
            }
            Caption {
              visible: !!detail.record.search && detail.record.stage !== "resolved"
              text: strings.t("queryLine").arg(detail.record.search || "").arg(detail.record.discovery?.failed
                ? strings.t("searchError") : detail.record.discovery?.at ? strings.t("checked").arg(root.date(detail.record.discovery.at))
                : strings.t("notChecked"))
            }
            Repeater {
              model: detail.record.stage !== "resolved" ? detail.matches : []
              delegate: RowLayout {
                id: match
                required property string modelData
                readonly property var item: detail.record.discovery?.matches?.[modelData] || ({})
                Layout.fillWidth: true
                ColumnLayout {
                  Layout.fillWidth: true
                  Caption { text: strings.t("possibleMatch").arg(match.modelData) }
                  Label { text: match.item.title || match.modelData; maximumLineCount: 2; elide: Text.ElideRight }
                }
                Action {
                  text: strings.t("view")
                  onClicked: root.openThread(match.modelData, match.item.kind)
                }
                Action {
                  text: strings.t("track")
                  onClicked: root.send("link", {ref: match.modelData})
                }
                IconAction {
                  iconText: "\u{F0156}"
                  tooltipText: strings.t("read")
                  onClicked: root.send("dismissMatch", {ref: match.modelData})
                }
              }
            }
            Repeater {
              model: detail.record.links
              delegate: RowLayout {
                id: threadRow
                required property string modelData
                readonly property var thread: root.threads[modelData] || ({})
                readonly property string role: detail.record.roles?.[modelData] || "unclassified"
                readonly property bool known: !!thread.kind && !root.tracker.snapshot.failed.includes(modelData)
                readonly property bool followed: thread.subscription === "SUBSCRIBED"
                readonly property string stateKey: thread.state !== "CLOSED" ? thread.state || "unavailable"
                  : thread.kind === "PullRequest" ? "unmerged" : thread.reason || "CLOSED"
                Layout.fillWidth: true
                ColumnLayout {
                  Layout.fillWidth: true
                  spacing: 0
                  Label {
                    text: threadRow.thread.title || threadRow.modelData
                    font.underline: linkHit.containsMouse || activeFocus
                    wrapMode: Text.NoWrap
                    elide: Text.ElideRight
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
                    text: threadRow.known && threadRow.thread.updatedAt
                      ? strings.t("threadLine").arg(threadRow.modelData).arg(strings.t(threadRow.stateKey)).arg(root.date(threadRow.thread.updatedAt))
                      : strings.t("statusLine").arg(threadRow.modelData).arg(strings.t(threadRow.known ? threadRow.stateKey : "unavailable"))
                  }
                  Caption {
                    text: strings.t("role." + threadRow.role)
                    color: threadRow.role === "upstream" ? Commons.Color.accent : root.dim
                  }
                  Caption {
                    visible: threadRow.role === "upstream" && (!!threadRow.thread.release || !!threadRow.thread.releaseError)
                    text: threadRow.thread.release ? strings.t("included").arg(threadRow.thread.release) : strings.t("releaseError")
                  }
                }
                IconAction {
                  visible: threadRow.known
                  iconText: threadRow.followed ? "\u{F009A}" : "\u{F009C}"
                  foreground: threadRow.followed ? Commons.Color.accent : root.dim
                  tooltipText: strings.t(threadRow.followed ? "unfollow" : "follow")
                  onClicked: root.tracker.run({action: "subscribe", id: root.currentId, ref: threadRow.modelData,
                    enabled: !threadRow.followed})
                }
              }
            }
            Action {
              visible: detail.record.links.filter(ref => root.threads[ref] && root.threads[ref].subscription !== "SUBSCRIBED").length > 1
              text: strings.t("followAll")
              fontSize: Style.font.caption
              onClicked: root.tracker.run({action: "subscribe", id: root.currentId, enabled: true})
            }
            Repeater {
              model: Object.keys(detail.record.packages)
              delegate: ColumnLayout {
                id: packageRow
                required property string modelData
                readonly property string target: detail.record.packages[modelData] || ""
                readonly property string available: root.tracker.snapshot.available?.[modelData] || ""
                readonly property string running: root.tracker.snapshot.running?.[modelData] || ""
                Layout.fillWidth: true
                spacing: 0
                Label {
                  text: strings.t("version").arg(packageRow.modelData).arg(root.tracker.snapshot.versions[packageRow.modelData] || strings.t("notInstalled"))
                }
                Caption {
                  visible: !!text
                  text: [packageRow.target && strings.t("target").arg(packageRow.target),
                    packageRow.available && strings.t("repoVersion").arg(packageRow.available),
                    packageRow.running && strings.t("running").arg(packageRow.running)].filter(Boolean).join("  ")
                }
              }
            }
            Caption {
              visible: !!detail.record.environment && Object.keys(detail.record.environment.versions).length > 0
              text: strings.t("baseline").arg(Object.entries(detail.record.environment?.versions || {}).map(pair => pair.join(" ")).join(", "))
            }
          }
          Section {
            name: "followUp"
            visible: detail.record.stage !== "resolved"
            note: detail.snoozed ? strings.t("quiet") : ""
            Flow {
              Layout.fillWidth: true
              Action {
                visible: detail.snoozed
                text: strings.t("resume")
                onClicked: root.send("snooze", {seconds: 0})
              }
              Action {
                visible: !detail.snoozed
                text: strings.t("tomorrow")
                onClicked: root.send("snooze", {seconds: 86400})
              }
              Action {
                visible: !detail.snoozed
                text: strings.t("week")
                onClicked: root.send("snooze", {seconds: 604800})
              }
              Action {
                visible: !detail.snoozed
                text: strings.t("mute")
                onClicked: root.send("snooze", {seconds: -1})
              }
            }
            Action {
              visible: detail.record.links.some(ref => root.threads[ref]?.public && !root.tracker.snapshot.failed.includes(ref))
              enabled: !root.tracker.briefing && detail.job?.state !== "running"
              text: strings.t("brief")
              onClicked: root.ask("briefConfirm", "brief", () => root.tracker.summarize(root.currentId))
            }
            Action {
              visible: !!detail.record.autoBrief || (root.tracker.snapshot.daily && detail.record.links.some(ref => root.threads[ref]?.public))
              text: strings.t(detail.record.autoBrief ? "autoOff" : "autoOn")
              onClicked: {
                if (detail.record.autoBrief) root.send("autoBrief", {enabled: false})
                else root.ask("autoConfirm", "autoOn", () => root.send("autoBrief", {enabled: true}))
              }
            }
          }
          Section {
            name: "history"
            visible: detail.history.length + (detail.record.timeline?.length || 0) + (detail.record.findings?.length || 0) > 0
            Repeater {
              model: detail.record.timeline || []
              delegate: Caption {
                required property var modelData
                text: strings.t("transition").arg(root.date(modelData.at) + "  " + modelData.subject).arg(strings.t(
                  ["missing", "unavailable", "modified"].includes(modelData.state) ? "file." + modelData.state : modelData.state))
              }
            }
            Repeater {
              model: detail.record.findings || []
              delegate: Label {
                required property var modelData
                text: root.date(modelData.at) + "  " + modelData.notes
              }
            }
            Repeater {
              model: detail.history
              delegate: ColumnLayout {
                id: past
                required property var modelData
                readonly property real when: modelData.at || modelData.resolution?.at || modelData.trial?.at || modelData.fix?.appliedAt || 0
                Layout.fillWidth: true
                spacing: 0
                Caption { visible: past.when > 0; text: root.date(past.when) }
                Caption { visible: !!past.modelData.investigation; text: strings.t("detachedHistory") }
                Label { visible: !!text; text: past.modelData.investigation?.title || "" }
                Label { visible: !!text; text: past.modelData.investigation?.notes || "" }
                Label { visible: !!text; text: past.modelData.investigation?.research?.summary || "" }
                Label { visible: !!text; text: past.modelData.fix?.change || "" }
                Label { visible: !!text; text: past.modelData.trial?.note || past.modelData.resolution?.trial?.note || "" }
                Label { visible: !!text; text: past.modelData.resolution?.verification || "" }
                Label { visible: !!text; text: past.modelData.restored || "" }
              }
            }
          }
        }

        ColumnLayout {
          id: fields
          property bool packaged: false
          property bool fixed: false
          property bool showSearch: false
          readonly property bool hasFix: !!(change.value.trim() || targets.value.trim() || rollback.value.trim() || verify.value.trim())
          visible: root.form === "edit"
          Layout.fillWidth: true
          spacing: Style.space(10)
          TextField {
            id: titleField
            Layout.fillWidth: true
            maximumLength: 120
            placeholderText: strings.t("problem")
            onTextEdited: {
              if (root.currentId || links.value || !text.startsWith("https://github.com/")) return
              const ref = root.normalize(text.trim())
              if (/^[\w.-]+\/[\w.-]+#[1-9]\d*$/.test(ref)) {
                links.value = ref
                text = ref
                selectAll()
              }
            }
          }
          Caption {
            visible: !!root.similar
            text: strings.t("similar").arg(root.similar?.title || "")
            color: Commons.Color.accent
          }
          RowLayout {
            Label { text: strings.t("shareInvestigation") }
            ToggleSwitch {
              id: share
              activeFocusOnTab: true
              hasCursor: activeFocus
              Keys.onReturnPressed: checked = !checked
              Keys.onSpacePressed: checked = !checked
              onToggled: checked = !checked
            }
          }
          Caption { text: strings.t(share.checked ? "shareHint" : "thisComputer") }
          Field { id: notes; label: strings.t("notes") }
          Field { id: links; label: strings.t("links"); hint: "owner/repo#123" }
          Repeater {
            model: root.form === "edit" && root.original?.stage !== "resolved" ? root.formLinks : []
            delegate: ColumnLayout {
              id: classification
              required property string modelData
              Layout.fillWidth: true
              Caption { text: classification.modelData }
              Flow {
                Layout.fillWidth: true
                spacing: Style.space(4)
                Repeater {
                  model: ["related", "downstream", "upstream"]
                  delegate: Action {
                    required property string modelData
                    selected: root.roles[classification.modelData] === modelData
                    bordered: selected
                    text: strings.t("role." + modelData)
                    tooltipText: strings.t("roleTip." + modelData)
                    onClicked: {
                      const next = Object.assign({}, root.roles)
                      next[classification.modelData] = modelData
                      root.roles = next
                    }
                  }
                }
              }
            }
          }
          Field {
            id: findings
            visible: root.original?.stage !== "resolved"
            label: strings.t("researchSummary")
            hint: strings.t("researchHint")
          }
          Caption {
            visible: fields.fixed && !["active", "resolved"].includes(root.original?.stage)
              && !["matched", "none"].includes(root.original?.research?.outcome)
            text: strings.t("researchRequired")
          }
          Action {
            visible: !fields.showSearch && root.original?.stage !== "resolved"
            text: strings.t("watchSearch")
            foreground: root.dim
            onClicked: {
              fields.showSearch = true
              queryField.forceActiveFocus()
            }
          }
          Caption { visible: queryField.visible; text: strings.t("searchConsent") }
          TextField {
            id: queryField
            visible: fields.showSearch && root.original?.stage !== "resolved"
            Layout.fillWidth: true
            maximumLength: 160
            placeholderText: strings.t("searchHint")
          }
          Field { id: packages; visible: fields.packaged; label: strings.t("packages"); hint: "hyprland>=0.57.2" }
          Action {
            visible: !fields.fixed
            text: strings.t(fields.packaged ? "addFix" : "moreFields")
            foreground: root.dim
            onClicked: {
              const first = fields.packaged ? change : packages
              fields.packaged = true
              fields.fixed = true
              first.focusField()
            }
          }
          Label { visible: fields.fixed; text: strings.t("fix"); font.bold: true; Layout.topMargin: Style.space(6) }
          Field { id: change; visible: fields.fixed; label: strings.t("change") }
          Field { id: targets; visible: fields.fixed; label: strings.t("targets") }
          Field { id: rollback; visible: fields.fixed; label: strings.t("rollback") }
          Field { id: verify; visible: fields.fixed; label: strings.t("verify") }
          Caption { text: strings.t("privacy") }
        }

        ColumnLayout {
          visible: root.form === "resolve"
          Layout.fillWidth: true
          spacing: Style.space(10)
          Field { id: verification; label: strings.t("verification") }
          RowLayout {
            visible: root.original?.stage === "active"
            Label { text: strings.t("removed") }
            ToggleSwitch {
              id: removed
              activeFocusOnTab: true
              hasCursor: activeFocus
              Keys.onReturnPressed: checked = !checked
              Keys.onSpacePressed: checked = !checked
              onToggled: checked = !checked
            }
          }
        }
      }
    }
    RowLayout {
      visible: !root.form && !root.entry && root.entries.length > 0
      spacing: Style.space(6)
      Caption {
        id: lastCheck
        readonly property real checkedAt: root.tracker.snapshot.lastCheck || 0
        property real now: Date.now()
        readonly property int minutes: Math.max(0, Math.floor((now / 1000 - checkedAt) / 60))
        onCheckedAtChanged: now = Date.now()
        onVisibleChanged: if (visible) now = Date.now()
        Timer {
          interval: 60000
          running: lastCheck.visible && !!root.Window.window?.visible && lastCheck.minutes < 1440
          repeat: true
          onTriggered: lastCheck.now = Date.now()
        }
        text: !checkedAt ? strings.t("notChecked") : minutes < 1 ? strings.t("justNow")
          : minutes < 60 ? strings.t("minutesAgo").arg(Commons.I18n.formatNumber(minutes))
          : minutes < 1440 ? strings.t("hoursAgo").arg(Commons.I18n.formatNumber(Math.floor(minutes / 60)))
          : strings.t("checked").arg(root.date(checkedAt))
      }
      Action {
        visible: root.entries.some(e => e.stage === "active")
        iconText: "\u{F06A9}"
        iconSize: Style.font.body
        fontSize: Style.font.caption
        text: strings.t("reviewAll")
        tooltipText: strings.t("reviewAllTip")
        onClicked: root.askAgent("reviewAll")
      }
      IconAction {
        visible: root.tracker.snapshot.daily
        iconText: "\u{F00ED}"
        selected: !!root.tracker.snapshot.weekly
        tooltipText: strings.t(root.tracker.snapshot.weekly ? "weeklyOff" : "weeklyOn")
        onClicked: root.tracker.run({action: "weekly", enabled: !root.tracker.snapshot.weekly})
      }
      Caption { Layout.fillWidth: false; text: strings.t("daily") }
      ToggleSwitch {
        trackHeight: Style.space(14)
        checked: root.tracker.snapshot.daily
        activeFocusOnTab: true
        hasCursor: activeFocus
        Keys.onReturnPressed: toggled()
        Keys.onSpacePressed: toggled()
        onToggled: root.tracker.run({action: "daily", enabled: !root.tracker.snapshot.daily})
      }
    }
  }

  ConfirmDialog {
    id: confirm
    property var accept: null
    property var returnTo: null
    function finish(run) {
      opened = false
      if (returnTo) returnTo.forceActiveFocus()
      if (run && accept) accept()
    }
    anchors.fill: parent
    background: Commons.Color.popups.background
    foreground: Commons.Color.popups.text
    scrim: Util.alpha(Commons.Color.popups.background, 0.8)
    Keys.onPressed: event => {
      handleKey(event)
      event.accepted = true
    }
    onCanceled: finish(false)
    onConfirmed: finish(true)
  }
}
