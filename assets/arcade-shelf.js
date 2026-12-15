/* arcade-shelf.js — persistent scores on the cabinet cards.
 * Reads the same localStorage records the cabinets write; a card with no
 * record keeps its descriptive meta line. Nothing leaves the device. */
(function () {
  'use strict';
  var A = window.VHArcade;
  if (!A) return;
  var LABELS = {
    draftNight: function (s) {
      return 'Your best grade ' + s.best + (s.streak ? ' · daily streak ' + s.streak : '');
    },
    eigenClash: function (s) { return 'Your best ' + s.best + '/10 clashes'; },
    forecastLab: function (s) { return 'Your best ' + s.best + '/10 calls'; }
  };
  Object.keys(LABELS).forEach(function (key) {
    var el = document.querySelector('[data-cabinet-meta="' + key + '"]');
    if (!el) return;
    var s = A.scoreStore('vh.' + key).get();
    if (s.best != null) el.textContent = LABELS[key](s);
  });
})();
