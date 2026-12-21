// The copy button in the corner of a block of text to paste somewhere.
document.addEventListener("click", function (e) {
  var b = e.target.closest && e.target.closest("button.copy");
  if (!b) return;
  navigator.clipboard.writeText(b.parentElement.querySelector("pre").textContent).then(function () {
    b.classList.add("ok"); b.title = "copied";
    // With counting on, the server is told which block was copied, and nothing else.
    if ("counting" in document.body.dataset && navigator.sendBeacon)
      navigator.sendBeacon("/e", new URLSearchParams({ n: "copied", what: b.parentElement.id || "" }));
    setTimeout(function () { b.classList.remove("ok"); b.title = "copy"; }, 1500);
  });
});
