import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtWebEngine
import "../theme.js" as T
import "../components"

Item {
    id: root
    objectName: "robotScreen"
    property var ctrl
    property int tab: 0
    property var robot: ctrl.robot
    property string currentStep: robot.motions && ctrl.simStepIndex >= 0 && robot.motions[ctrl.simStepIndex] ? robot.motions[ctrl.simStepIndex].step : ""

    // Rating dimensions: read defensively from wherever the backend
    // exposes them (ctrl.ratingDimensions, project.ratingDimensions),
    // as a list of {label|name, score|value} or a {key: score} map.
    // Gap notes come from project.ratingNotes. Empty = unrated.
    function dimLabel(k) {
        if (k === "cause_effect" || k === "causeEffect") return "Cause→effect"
        var s = String(k).replace(/_/g, " ")
        return s.charAt(0).toUpperCase() + s.slice(1)
    }
    function ratingDims() {
        var raw = null
        if (ctrl.ratingDimensions !== undefined && ctrl.ratingDimensions !== null) raw = ctrl.ratingDimensions
        else if (ctrl.project && ctrl.project.ratingDimensions) raw = ctrl.project.ratingDimensions
        var out = []
        if (!raw) return out
        if (Array.isArray(raw)) {
            for (var i = 0; i < raw.length; i++) {
                var d = raw[i]
                if (d && typeof d === "object") {
                    var sc = (d.score !== undefined ? d.score : d.value)
                    out.push({label: d.label || dimLabel(d.name || d.key || ("Dimension " + (i + 1))),
                              score: sc, note: d.note || ""})
                }
            }
        } else if (typeof raw === "object") {
            for (var k in raw) {
                var v = raw[k]
                if (typeof v === "number") out.push({label: dimLabel(k), score: v, note: ""})
                else if (v && typeof v === "object")
                    out.push({label: dimLabel(k), score: (v.score !== undefined ? v.score : v.value), note: v.note || ""})
            }
        }
        return out
    }
    property var dims: ratingDims()
    property var gapNotes: (ctrl.project && ctrl.project.ratingNotes) || []
    property bool rated: (ctrl.project.rating || 0) > 0 || dims.length > 0

    ColumnLayout {
        anchors.fill: parent; anchors.margins: 20; spacing: 10
        RowLayout {
            Layout.fillWidth: true
            spacing: 12
            Column {
                Layout.fillWidth: true
                spacing: 2
                Text { text: "Robot Design & Simulation — " + (robot.name || ""); color: T.txt; font.pixelSize: 22; font.bold: true; elide: Text.ElideRight; width: parent.width }
                Text {
                    text: robot.source === "app-derived" ? "Spec derived in-app from your approved steps (design station returned no spec)" : "Designed from your approved steps"
                    color: T.mut; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width
                }
            }
            Chip {
                text: root.rated ? "Blueprint rating " + (ctrl.project.rating || 0).toFixed(1) + "/10" : "Rating unavailable"
                chipColor: !root.rated ? T.mut : ((ctrl.project.rating || 0) >= 6.5 ? T.ok : T.warn)
            }
            GlowButton { objectName: "simulateBtn"; text: "▶ Simulate"; onClicked: { root.tab = 0; ctrl.setSimTime(0); ctrl.setSimPlaying(true) } }
        }

        // rating detail strip (dimensions + gap notes, honest unrated state)
        Card {
            Layout.fillWidth: true
            height: ratingCol.implicitHeight + 20
            Column {
                id: ratingCol
                anchors.fill: parent; anchors.margins: 10; spacing: 4
                Text {
                    visible: root.dims.length > 0
                    text: root.dims.map(function(d) {
                        return d.label + " " + (d.score !== undefined && d.score !== null ? Number(d.score).toFixed(Number(d.score) % 1 === 0 ? 0 : 1) : "—")
                    }).join("  ·  ")
                    color: T.txt; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                }
                Text {
                    visible: root.dims.length === 0 && root.rated
                    text: "Overall rating " + (ctrl.project.rating || 0).toFixed(1) + "/10 — dimension breakdown not recorded for this build."
                    color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                }
                Text {
                    visible: !root.rated
                    text: "Rating unavailable — this blueprint has not been rated yet. Build the robot to run the rating station."
                    color: T.warn; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                }
                Repeater {
                    model: root.gapNotes
                    delegate: Text {
                        text: "• " + modelData
                        color: T.mut; font.pixelSize: 11; wrapMode: Text.Wrap; width: ratingCol.width
                    }
                }
            }
        }

        Row {
            spacing: 6
            Repeater {
                model: ["3D View", "Blueprint", "Code", "Control Panel"]
                delegate: Rectangle {
                    objectName: "tabBtn" + index
                    width: tabLabel.implicitWidth + 30; height: 34; radius: 10
                    color: root.tab === index ? "#0a2a52" : T.card
                    border.color: root.tab === index ? T.cyan : T.line; border.width: 1
                    Text { id: tabLabel; anchors.centerIn: parent; text: modelData; color: root.tab === index ? T.txt : T.mut; font.pixelSize: 13; font.bold: root.tab === index }
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        onWheel: (wheel) => { wheel.accepted = false }
                        onClicked: root.tab = index
                    }
                }
            }
        }

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            // ---- 3D tab
            RowLayout {
                visible: root.tab === 0
                anchors.fill: parent; spacing: 14
                Card {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 10; spacing: 8
                        Item {
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            Layout.minimumHeight: 150
                            RobotScene {
                                id: scene
                                objectName: "robotScene"
                                anchors.fill: parent
                                robot: root.robot
                                pose: ctrl.pose
                                sceneState: ctrl.sceneState
                                currentStepTitle: root.currentStep
                            }
                            Rectangle {
                                anchors.left: parent.left; anchors.top: parent.top; anchors.margins: 12
                                width: Math.min(parent.width - 24, effText.implicitWidth + 26); height: 34; radius: 10
                                color: "#0a1a33"; opacity: 0.94; border.color: T.cyan; border.width: 1
                                visible: (ctrl.sceneState.caption || "") !== ""
                                Text {
                                    id: effText
                                    anchors.centerIn: parent
                                    text: "● " + (ctrl.sceneState.caption || "")
                                    color: T.txt; font.pixelSize: 13; font.bold: true
                                    elide: Text.ElideRight; width: parent.width - 22
                                }
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            SmallBtn { objectName: "restartBtn"; text: "⏮"; onClicked: ctrl.setSimTime(0) }
                            SmallBtn { objectName: "playBtn"; text: ctrl.simPlaying ? "❚❚ Pause" : "▶ Play"; onClicked: ctrl.setSimPlaying(!ctrl.simPlaying) }
                            Text { text: ctrl.simTime.toFixed(1) + "s"; color: T.mut; font.pixelSize: 12 }
                            Slider {
                                objectName: "simSlider"
                                Layout.fillWidth: true
                                from: 0; to: Math.max(ctrl.simDuration, 0.1); value: ctrl.simTime
                                onMoved: ctrl.setSimTime(value)
                            }
                            Text { text: ctrl.speed.toFixed(1) + "x"; color: T.mut; font.pixelSize: 12 }
                            Slider { objectName: "speedSlider"; width: 70; from: 0.25; to: 2; stepSize: 0.25; value: ctrl.speed; onMoved: ctrl.setSpeed(value) }
                        }
                        // step markers
                        Item {
                            Layout.fillWidth: true
                            height: 34
                            Repeater {
                                model: root.robot.motions || []
                                delegate: Item {
                                    objectName: "stepMarker" + index
                                    property real frac: (function() {
                                        var acc = 0
                                        for (var i = 0; i < index; i++) acc += root.robot.motions[i].duration
                                        return ctrl.simDuration > 0 ? acc / ctrl.simDuration : 0
                                    })()
                                    // Markers share the strip width so many
                                    // steps never paint over each other;
                                    // cramped markers show just the number
                                    // (the current step keeps its title).
                                    property real markerW: Math.max(26, Math.min(130, parent.width / Math.max(1, (root.robot.motions || []).length)))
                                    x: Math.min(parent.width * frac, parent.width - markerW)
                                    width: markerW; height: 34
                                    Column {
                                        Rectangle {
                                            width: 11; height: 11; radius: 6
                                            color: index === ctrl.simStepIndex ? T.cyan : T.card2
                                            border.color: T.cyan; border.width: 1
                                        }
                                        Text {
                                            text: markerW < 90 && index !== ctrl.simStepIndex ? String(index + 1) : (index + 1) + ". " + modelData.step
                                            color: index === ctrl.simStepIndex ? T.cyan : T.mut; font.pixelSize: 10; font.bold: index === ctrl.simStepIndex; width: markerW - 2; elide: Text.ElideRight
                                        }
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onWheel: (wheel) => { wheel.accepted = false }
                                        onClicked: { ctrl.setSimTime(ctrl.stepStarts[index] + 0.01); ctrl.setSimPlaying(true) }
                                    }
                                }
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: root.currentStep ? "Now: " + root.currentStep + (robot.motions[ctrl.simStepIndex].causeEffect ? " → " + robot.motions[ctrl.simStepIndex].causeEffect : "") : "Press Simulate to watch the robot perform the task."
                            color: T.txt; font.pixelSize: 13; elide: Text.ElideRight
                        }
                    }
                }
                // side info: own bounded, scrollable column (was a plain
                // Column taller than the tab area — bottom cards clipped
                // with no way to reach them)
                Flickable {
                    id: side3dScroll
                    objectName: "robotSideScroll"
                    Layout.preferredWidth: 316
                    Layout.fillHeight: true
                    clip: true
                    contentWidth: width
                    contentHeight: side3dCol.height
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
                    Column {
                        id: side3dCol
                        width: side3dScroll.width - 14; spacing: 14
                        Card {
                            width: parent.width; height: dimsCol.implicitHeight + 28
                            Column {
                                id: dimsCol
                                anchors.fill: parent; anchors.margins: 14; spacing: 6
                                Text { text: "Dimensions"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                                Text { text: "Height:  " + (robot.dims ? robot.dims.height_mm : "—") + " mm"; color: T.txt; font.pixelSize: 13 }
                                Text { text: "Reach:  " + (robot.dims ? robot.dims.reach_mm : "—") + " mm"; color: T.txt; font.pixelSize: 13 }
                                Text { text: "Payload (est.):  " + (robot.dims ? robot.dims.payload_kg : "—") + " kg"; color: T.txt; font.pixelSize: 13 }
                                Text { text: "End effector:  " + (robot.effectorType || "").replace("_", " "); color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                                Text { text: "Task progress: " + (ctrl.simDuration > 0 ? Math.round(ctrl.simTime / ctrl.simDuration * 100) : 0) + "%"; color: T.mut; font.pixelSize: 13 }
                                Text { text: "Actions: " + (ctrl.simStepIndex + 1) + " / " + ((robot.motions || []).length); color: T.mut; font.pixelSize: 13 }
                            }
                        }
                        Card {
                            width: parent.width; height: pathCol.implicitHeight + 28
                            Column {
                                id: pathCol
                                anchors.fill: parent; anchors.margins: 14; spacing: 6
                                Text { text: "Motion Path (top view)"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                                Canvas {
                                    id: pathCanvas
                                    width: parent.width; height: 140
                                    // Repaint as the sim clock moves so the
                                    // position dot tracks playback. (A
                                    // Connections onChanged here warned
                                    // "no signal matches" and never fired:
                                    // ctrl is a var property set after
                                    // creation.)
                                    property real simT: ctrl ? ctrl.simTime : 0
                                    onSimTChanged: requestPaint()
                                    property var pathPts: robot.motionPath || []
                                    onPathPtsChanged: requestPaint()
                                    onPaint: {
                                        var ctx = getContext("2d")
                                        ctx.clearRect(0, 0, width, height)
                                        var pts = robot.motionPath || []
                                        if (pts.length < 2) return
                                        var minX = 1e9, maxX = -1e9, minZ = 1e9, maxZ = -1e9
                                        for (var i = 0; i < pts.length; i++) {
                                            minX = Math.min(minX, pts[i].x); maxX = Math.max(maxX, pts[i].x)
                                            minZ = Math.min(minZ, pts[i].z); maxZ = Math.max(maxZ, pts[i].z)
                                        }
                                        var sx = width / Math.max(maxX - minX, 1), sz = height / Math.max(maxZ - minZ, 1)
                                        ctx.strokeStyle = "#00e5ff"; ctx.lineWidth = 2; ctx.beginPath()
                                        for (var j = 0; j < pts.length; j++) {
                                            var x = (pts[j].x - minX) * sx, y = (pts[j].z - minZ) * sz
                                            if (j === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y)
                                        }
                                        ctx.stroke()
                                        var cur = Math.floor((ctrl.simDuration > 0 ? ctrl.simTime / ctrl.simDuration : 0) * (pts.length - 1))
                                        ctx.fillStyle = "#2ee66b"; ctx.beginPath()
                                        ctx.arc((pts[cur].x - minX) * sx, (pts[cur].z - minZ) * sz, 4, 0, Math.PI * 2); ctx.fill()
                                    }
                                }
                            }
                        }
                        Card {
                            width: parent.width; height: safetyCol.implicitHeight + 28
                            Column {
                                id: safetyCol
                                anchors.fill: parent; anchors.margins: 14; spacing: 5
                                Text { text: "Safety Limits"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                                Text { text: "Max tool speed: " + (robot.safety ? robot.safety.max_tool_speed_mm_s : "—") + " mm/s"; color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                                Text { text: robot.safety ? robot.safety.estop : ""; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                                Text { text: "QNX two-process supervision: monitor heartbeats the controller every 100 ms; loss latches a stop."; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                            }
                        }
                    }
                }
            }

            // ---- Blueprint tab
            RowLayout {
                visible: root.tab === 1
                anchors.fill: parent; spacing: 14
                Card {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    WebEngineView {
                        objectName: "blueprintView"
                        anchors.fill: parent; anchors.margins: 8
                        url: ctrl.blueprintUrl
                        backgroundColor: T.bg
                    }
                }
                Flickable {
                    id: bpSideScroll
                    objectName: "blueprintSideScroll"
                    Layout.preferredWidth: 316
                    Layout.fillHeight: true
                    clip: true
                    contentWidth: width
                    contentHeight: bpSideCol.height
                    ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
                    // Beside a visible WebEngineView, QtQuick stops
                    // delivering wheel events to a Flickable's built-in
                    // wheel handling (drag still works) — proven in the
                    // scroll audit. A WheelHandler still receives them,
                    // so scroll explicitly here.
                    WheelHandler {
                        onWheel: (ev) => {
                            var d = ev.pixelDelta.y !== 0 ? ev.pixelDelta.y : ev.angleDelta.y * 0.6
                            var maxY = Math.max(0, bpSideScroll.contentHeight - bpSideScroll.height)
                            bpSideScroll.contentY = Math.max(0, Math.min(maxY, bpSideScroll.contentY - d))
                            ev.accepted = true
                        }
                    }
                    Column {
                        id: bpSideCol
                        width: bpSideScroll.width - 14; spacing: 14
                        Card {
                            width: parent.width; height: overviewCol.implicitHeight + 28
                            Column {
                                id: overviewCol
                                anchors.fill: parent; anchors.margins: 14; spacing: 6
                                Text { text: "Design Overview"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                                Text { text: robot.summary || ""; color: T.txt; font.pixelSize: 13; wrapMode: Text.Wrap; width: parent.width }
                                Text { text: "Recovered evidence alignment: " + ctrl.steps.filter(s => s.included && !s.fitted).length + "/" + ctrl.steps.filter(s => s.included).length + " steps recovered"; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                                Text { text: root.rated ? "Rating: " + (ctrl.project.rating || 0).toFixed(1) + "/10" : "Rating unavailable"; color: T.mut; font.pixelSize: 12 }
                                Repeater {
                                    model: root.dims
                                    delegate: Text {
                                        text: modelData.label + ": " + (modelData.score !== undefined && modelData.score !== null ? Number(modelData.score).toFixed(1) : "—") + (modelData.note ? " — " + modelData.note : "")
                                        color: T.txt; font.pixelSize: 12; wrapMode: Text.Wrap; width: overviewCol.width
                                    }
                                }
                                Repeater {
                                    model: root.gapNotes
                                    delegate: Text {
                                        text: "• " + modelData
                                        color: T.warn; font.pixelSize: 11; wrapMode: Text.Wrap; width: overviewCol.width
                                    }
                                }
                            }
                        }
                        Card {
                            width: parent.width; height: costsCol.implicitHeight + 28
                            Column {
                                id: costsCol
                                anchors.fill: parent; anchors.margins: 14; spacing: 5
                                Text { text: "Materials & Cost Estimate"; color: T.cyan; font.pixelSize: 15; font.bold: true }
                                Text { text: "Basic:  ₦" + (robot.costs ? robot.costs.tiers.Basic.toLocaleString() : "—"); color: T.txt; font.pixelSize: 13 }
                                Text { text: "Standard:  ₦" + (robot.costs ? robot.costs.tiers.Standard.toLocaleString() : "—"); color: T.txt; font.pixelSize: 13 }
                                Text { text: "Premium:  ₦" + (robot.costs ? robot.costs.tiers.Premium.toLocaleString() : "—"); color: T.txt; font.pixelSize: 13 }
                                Text { text: "Estimates from part masses and Nigerian market rates — confirm before buying."; color: T.mut; font.pixelSize: 11; wrapMode: Text.Wrap; width: parent.width }
                            }
                        }
                        Card {
                            width: parent.width; height: signCol.implicitHeight + 28
                            Column {
                                id: signCol
                                anchors.fill: parent; anchors.margins: 14; spacing: 8
                                Text {
                                    text: ctrl.project.signoff && ctrl.project.signoff.name ? "✓ Blueprint Ready for Use" : "Blueprint awaiting sign-off"
                                    color: ctrl.project.signoff && ctrl.project.signoff.name ? T.ok : T.warn; font.pixelSize: 16; font.bold: true
                                    wrapMode: Text.Wrap; width: parent.width
                                }
                                Text {
                                    visible: !!(ctrl.project.signoff && ctrl.project.signoff.name)
                                    text: ctrl.project.signoff ? "Signed: " + (ctrl.project.signoff.name || "") + " · " + (ctrl.project.signoff.date || "") : ""
                                    color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                                }
                                Flow {
                                    spacing: 8; width: parent.width
                                    GlowButton { objectName: "exportBtn"; text: "Export HTML + QNX"; onClicked: ctrl.exportProject() }
                                    GlowButton { objectName: "signoffToggleBtn"; text: "Require Sign-Off"; primary: false; onClicked: signoffRow.visible = !signoffRow.visible }
                                }
                                Flow {
                                    id: signoffRow
                                    visible: false; spacing: 8; width: parent.width
                                    TextField {
                                        objectName: "signNameField"
                                        id: signName; width: 170; height: 36
                                        placeholderText: "Teacher name"; color: T.txt; placeholderTextColor: T.mut
                                        background: Rectangle { color: T.card2; radius: 10; border.color: T.line }
                                    }
                                    GlowButton { objectName: "signOffBtn"; text: "Sign off"; onClicked: ctrl.signOff(signName.text) }
                                }
                                Text {
                                    text: ctrl.project.exports && ctrl.project.exports.qnx_host_check ? "QNX package host check: " + (ctrl.project.exports.qnx_host_check.ok ? "OK" : "FAILED") : "Export generates the QNX control package from this spec."
                                    color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width
                                }
                            }
                        }
                    }
                }
            }

            // ---- Code tab
            Card {
                visible: root.tab === 2
                anchors.fill: parent
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 14; spacing: 8
                    Text { text: "Machine Code (Python) — the QNX package runs the same motion table in C"; color: T.cyan; font.pixelSize: 15; font.bold: true; Layout.fillWidth: true; elide: Text.ElideRight }
                    Flickable {
                        id: codeScroll
                        objectName: "codeScroll"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        contentWidth: codeText.width
                        contentHeight: codeText.height
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
                        ScrollBar.horizontal: ScrollBar { policy: ScrollBar.AsNeeded }
                        Text {
                            id: codeText
                            text: robot.codePython || ""
                            color: "#bfe9ff"; font.family: "monospace"; font.pixelSize: 13
                        }
                    }
                    SmallBtn { objectName: "copyCodeBtn"; text: "Copy code"; onClicked: ctrl.copyText(robot.codePython || "") }
                }
            }

            // ---- Control Panel tab
            RowLayout {
                visible: root.tab === 3
                anchors.fill: parent; spacing: 14
                Card {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    RobotScene { anchors.fill: parent; anchors.margins: 10; robot: root.robot; pose: ctrl.pose; sceneState: ctrl.sceneState; currentStepTitle: root.currentStep }
                }
                Card {
                    Layout.preferredWidth: 316
                    Layout.fillHeight: true
                    Flickable {
                        id: panelScroll
                        objectName: "panelScroll"
                        anchors.fill: parent; anchors.margins: 14
                        clip: true
                        contentWidth: width
                        contentHeight: panelCol.height
                        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
                        Column {
                            id: panelCol
                            width: panelScroll.width - 14; spacing: 10
                            Text { text: "Control Panel"; color: T.cyan; font.pixelSize: 16; font.bold: true }
                            Row {
                                spacing: 10
                                Text { text: "Auto Mode"; color: T.txt; font.pixelSize: 13; anchors.verticalCenter: parent.verticalCenter }
                                Switch { objectName: "autoSwitch"; checked: ctrl.autoMode; onToggled: ctrl.setAutoMode(checked) }
                            }
                            Text { text: ctrl.autoMode ? "Auto: the robot runs the motion program." : "Manual: drag the joint sliders to pose the robot."; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                            Repeater {
                                model: [
                                    {j: "base_yaw", l: "Base yaw", mn: -170, mx: 170},
                                    {j: "shoulder", l: "Shoulder", mn: -10, mx: 120},
                                    {j: "elbow", l: "Elbow", mn: -140, mx: 140},
                                    {j: "wrist", l: "Wrist", mn: -120, mx: 120},
                                    {j: "gripper", l: "Gripper", mn: 0, mx: 1}
                                ]
                                delegate: Column {
                                    width: parent.width; spacing: 2
                                    Text { text: modelData.l + ": " + (ctrl.manualPose[modelData.j] || 0).toFixed(modelData.j === "gripper" ? 2 : 0); color: T.txt; font.pixelSize: 12 }
                                    Slider {
                                        objectName: "joint-" + modelData.j
                                        width: parent.width
                                        from: modelData.mn; to: modelData.mx
                                        value: ctrl.manualPose[modelData.j] || 0
                                        enabled: !ctrl.autoMode
                                        onMoved: ctrl.setManualJoint(modelData.j, value)
                                    }
                                }
                            }
                            GlowButton { objectName: "startRobotBtn"; text: "Start Robot"; onClicked: { ctrl.setAutoMode(true); ctrl.setSimTime(0); ctrl.setSimPlaying(true) } }
                            Text { text: "Safety: joint sliders respect the spec's soft limits; the QNX monitor latches a stop on heartbeat loss."; color: T.mut; font.pixelSize: 12; wrapMode: Text.Wrap; width: parent.width }
                        }
                    }
                }
            }
        }
    }
}
