import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import "../theme.js" as T
import "../components"

Item {
    id: root
    objectName: "projectsScreen"
    property var ctrl
    property string pendingVideo: ""

    // Turn a file URL into a plain OS path for display: strip
    // "file://", drop the leading slash before a Windows drive
    // letter ("/C:/..." -> "C:/..."), undo percent-escaping.
    // Python re-normalizes on createProject regardless.
    function cleanVideoPath(url) {
        var p = decodeURIComponent(url.toString().replace(/^file:\/\//, ""))
        if (p.length >= 3 && p.charAt(0) === "/" && p.charAt(2) === ":")
            p = p.substring(1)
        return p
    }

    FileDialog {
        id: videoPicker
        title: "Choose a task video"
        nameFilters: ["Video files (*.mp4 *.mov *.mkv *.webm *.avi)", "All files (*)"]
        onAccepted: root.pendingVideo = root.cleanVideoPath(selectedFile)
    }

    // DropArea sits UNDER the scrolling content: drops still reach it
    // (the Flickable does not accept drops), but it can never sit in
    // front of the wheel/drag path of the project list.
    DropArea {
        anchors.fill: parent
        onDropped: (drop) => {
            if (drop.hasUrls) {
                root.pendingVideo = root.cleanVideoPath(drop.urls[0])
                newCard.visible = true
            }
        }
    }

    Flickable {
        id: pageScroll
        objectName: "projectsScroll"
        anchors.fill: parent
        clip: true
        contentWidth: width
        contentHeight: col.height + 44
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AlwaysOn }
        Column {
            id: col
            x: 28; y: 22; width: pageScroll.width - 56; spacing: 18

            RowLayout {
                width: parent.width
                spacing: 12
                Column {
                    Layout.fillWidth: true
                    Text { text: "Welcome to Mimforge"; color: T.txt; font.pixelSize: 30; font.bold: true; elide: Text.ElideRight; width: parent.width }
                    Text { text: "Turn real actions into intelligent robots"; color: T.mut; font.pixelSize: 15; elide: Text.ElideRight; width: parent.width }
                }
                GlowButton {
                    objectName: "newAnalysisBtn"
                    text: "+  NEW VIDEO ANALYSIS"
                    onClicked: newCard.visible = !newCard.visible
                }
            }

            Card {
                id: newCard
                visible: false
                width: parent.width
                height: newCol.implicitHeight + 36
                Column {
                    id: newCol
                    anchors.fill: parent; anchors.margins: 18; spacing: 10
                    Text { text: "New Project"; color: T.txt; font.pixelSize: 18; font.bold: true }
                    Flow {
                        spacing: 10; width: parent.width
                        TextField {
                            objectName: "titleField"
                            id: titleField
                            width: Math.min(320, parent.width); height: 40
                            placeholderText: "Project title (e.g. Dishwashing Robot Test)"
                            color: T.txt; placeholderTextColor: T.mut
                            background: Rectangle { color: T.card2; radius: 10; border.color: T.line }
                        }
                        GlowButton { objectName: "chooseVideoBtn"; text: "Choose video…"; primary: false; onClicked: videoPicker.open() }
                        GlowButton {
                            objectName: "createProjectBtn"
                            text: "Create project"
                            enabledBtn: titleField.text.trim().length > 0 && root.pendingVideo.length > 0
                            onClicked: ctrl.createProject(titleField.text, root.pendingVideo)
                        }
                    }
                    Text {
                        text: root.pendingVideo ? "Video: " + root.pendingVideo : "Pick a video of a person performing a task (1 minute or less works best). You can also drop a video file onto this window."
                        color: T.mut; font.pixelSize: 12; elide: Text.ElideMiddle; width: parent.width
                    }
                }
            }

            Text { text: "My Projects"; color: T.txt; font.pixelSize: 20; font.bold: true }
            Flow {
                width: parent.width; spacing: 16
                Repeater {
                    model: ctrl.projects
                    delegate: Card {
                        width: Math.min(320, col.width); height: 268
                        Column {
                            anchors.fill: parent; anchors.margins: 12; spacing: 8
                            Rectangle {
                                width: parent.width; height: 140; radius: 12; color: "#0d1b33"; clip: true
                                Image {
                                    anchors.fill: parent
                                    source: modelData.thumb
                                    fillMode: Image.PreserveAspectCrop
                                    visible: modelData.thumb !== ""
                                }
                                Text {
                                    anchors.centerIn: parent
                                    text: modelData.thumb === "" ? "No video analysed yet" : ""
                                    color: T.mut; font.pixelSize: 13
                                }
                                Chip {
                                    anchors.top: parent.top; anchors.right: parent.right; anchors.margins: 8
                                    text: modelData.status
                                    chipColor: modelData.status === "Completed" ? T.ok : (modelData.status === "In Progress" ? T.blue : T.warn)
                                }
                            }
                            Text { text: modelData.title; color: T.txt; font.pixelSize: 16; font.bold: true; elide: Text.ElideRight; width: parent.width }
                            Text {
                                text: (modelData.task ? modelData.task + " · " : "") + modelData.percent + "% ready" + (modelData.rating ? " · rating " + modelData.rating.toFixed(1) + "/10" : "")
                                color: T.mut; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width
                            }
                            Rectangle {
                                width: parent.width; height: 6; radius: 3; color: T.line
                                Rectangle {
                                    width: parent.width * modelData.percent / 100; height: 6; radius: 3
                                    gradient: Gradient { orientation: Gradient.Horizontal; GradientStop { position: 0; color: "#0a84ff" } GradientStop { position: 1; color: T.cyan } }
                                    Behavior on width { NumberAnimation { duration: 500 } }
                                }
                            }
                            GlowButton {
                                objectName: "projectOpenBtn"
                                width: parent.width
                                text: modelData.status === "Completed" ? "View Project →" : "Continue →"
                                primary: false
                                onClicked: ctrl.openProject(modelData.id)
                            }
                        }
                    }
                }
            }

            Text { text: "Quick Stats"; color: T.txt; font.pixelSize: 20; font.bold: true }
            Row {
                spacing: 16; width: parent.width
                Repeater {
                    model: [
                        {n: ctrl.stats.total, l: "Total Projects"},
                        {n: ctrl.stats.completed, l: "Completed"},
                        {n: ctrl.stats.inProgress, l: "In Progress"},
                        {n: ctrl.stats.avgRating ? ctrl.stats.avgRating + "/10" : "—", l: "Avg Blueprint Rating"}
                    ]
                    delegate: Card {
                        width: (col.width - 48) / 4; height: 96
                        Column {
                            anchors.centerIn: parent; spacing: 2; width: parent.width - 12
                            Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.n; color: T.cyan; font.pixelSize: 26; font.bold: true }
                            Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.l; color: T.mut; font.pixelSize: 12; elide: Text.ElideRight; width: parent.width; horizontalAlignment: Text.AlignHCenter }
                        }
                    }
                }
            }
        }
    }
}
