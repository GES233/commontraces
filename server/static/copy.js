// The copy button in the corner of a block of text to paste somewhere.
document.addEventListener("click", function (e) {
  var b = e.target.closest && e.target.closest("button.copy");
  if (!b) return;
  navigator.clipboard.writeText(b.parentElement.querySelector("pre").textContent).then(function () {
    b.classList.add("ok"); b.title = "copied";
    setTimeout(function () { b.classList.remove("ok"); b.title = "copy"; }, 1500);
  });
});
