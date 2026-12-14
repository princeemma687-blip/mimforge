import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import "../theme.js" as T
import "../components"

Item {
    id: root
    objectName: "projectsScreen"
    property var ctrl
    property string pendingVideo: ""

    FileDialog {
        id: videoPicker
        title: "Choose a task video"
        nameFilters: ["Video files (*.mp4 *.mov *.mkv *.webm *.avi)", "All files (*)"]
        onAccepted: root.pendingVideo = selectedFile.toString().replace("file://", "")
    }

    Flickable {
        anchors.fill: parent
        contentHeight: col.height + 40
        clip: true
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        Column {
            id: col
            x: 28; y: 22; width: root.width - 56; spacing: 18

            Row {
                width: parent.width
                Column {
                    width: parent.width - 260
                    Text { text: "Welcome to Mimforge"; color: T.txt; font.pixelSize: 30; font.bold: true }
                    Text { text: "Turn real actions into intelligent robots"; color: T.mut; font.pixelSize: 15 }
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
                width: parent.width; height: 150
                Column {
                    anchors.fill: parent; anchors.margins: 18; spacing: 10
                    Text { text: "New Project"; color: T.txt; font.pixelSize: 18; font.bold: true }
                    Row {
                        spacing: 10; width: parent.width
                        TextField {
                            objectName: "titleField"
                            id: titleField
                            width: 320; height: 40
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
                        width: 320; height: 268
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
                                color: T.mut; font.pixelSize: 12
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
                            anchors.centerIn: parent; spacing: 2
                            Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.n; color: T.cyan; font.pixelSize: 26; font.bold: true }
                            Text { anchors.horizontalCenter: parent.horizontalCenter; text: modelData.l; color: T.mut; font.pixelSize: 12 }
                        }
                    }
                }
            }
        }
    }
    DropArea {
        anchors.fill: parent
        onDropped: (drop) => {
            if (drop.hasUrls) {
                root.pendingVideo = drop.urls[0].toString().replace("file://", "")
                newCard.visible = true
            }
        }
    }
}
