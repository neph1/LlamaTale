function exportStory() {
    var ajax = new XMLHttpRequest();
    ajax.open("POST", "input", true);
    ajax.setRequestHeader("Content-type","application/x-www-form-urlencoded; charset=UTF-8");
    var encoded_cmd = encodeURIComponent('!export_story');
    console.log("Exporting story: " + encoded_cmd);
    ajax.send("cmd=" + encoded_cmd);
}
