(function () {
  "use strict";
  var form = document.querySelector("#kontakt form");
  var button = form.querySelector("button");
  var label = button.textContent;
  form.addEventListener("submit", function () {
    button.disabled = true;
    button.textContent = button.dataset.pending;
  });
  window.addEventListener("pageshow", function () {
    button.disabled = false;
    button.textContent = label;
  });
})();
