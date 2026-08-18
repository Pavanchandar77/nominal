/* Shared public-site shell for Aureline. */
(function () {
  var BRAND = "AURELINE";
  var TAG = "Engineering models should be testable";
  var LOGO = '<svg viewBox="0 0 32 32" aria-hidden="true">' +
    '<rect width="32" height="32" rx="6" fill="#c8ff3d"/>' +
    '<path d="M8 23 15.9 8h2.5l5.6 15h-3.3l-1.4-4h-6.9l-1.8 4H8Zm5.6-6.7h4.8L16.2 10l-2.6 6.3Z" fill="#0b1012"/>' +
    '</svg>';
  var base = "";

  function nav() {
    return '<header class="nav"><div class="wrap nav-in">' +
      '<a class="logo" href="' + base + 'index.html">' + LOGO + '<span>' + BRAND + '</span></a>' +
      '<button class="nav-toggle" aria-label="Menu">Menu</button>' +
      '<nav class="nav-links">' +
      '<a href="' + base + 'index.html#system">System</a>' +
      '<a href="' + base + 'index.html#proof">Proof</a>' +
      '<a href="' + base + 'docs/index.html">Docs</a>' +
      '<a href="' + base + 'blog/index.html">Field notes</a>' +
      '<a class="nav-cta" href="' + base + 'pricing.html#download">Download Aureline <span>↗</span></a>' +
      '</nav></div></header>';
  }

  function footer() {
    var y = document.body.getAttribute("data-year") || "2026";
    return '<footer class="site"><div class="wrap">' +
      '<div class="foot-grid">' +
      '<div class="foot-brand"><a class="logo" href="' + base + 'index.html">' + LOGO + '<span>' + BRAND + '</span></a>' +
      '<p class="foot-blurb">' + TAG + '. Aureline is a local-first verification system for the equations, tolerances, and assumptions behind physical design.</p>' +
      '<p class="foot-signal"><span class="signal-dot"></span> Local computation. No account. No telemetry.</p></div>' +
      '<div><h4>System</h4><a href="' + base + 'index.html#system">How it works</a><a href="' + base + 'index.html#proof">Verification proof</a><a href="' + base + 'index.html#reality">Reality loop</a><a href="' + base + 'pricing.html">Licensing</a></div>' +
      '<div><h4>Resources</h4><a href="' + base + 'docs/index.html">Documentation</a><a href="' + base + 'docs/index.html#language">Sheet language</a><a href="' + base + 'blog/index.html">Field notes</a><a href="' + base + 'docs/index.html#ci">CI usage</a></div>' +
      '<div><h4>Company</h4><a href="mailto:hello@aureline.systems">Contact</a><a href="' + base + 'pricing.html#faq">FAQ</a><a href="' + base + 'pricing.html#download">Download</a><a href="' + base + 'pricing.html#licence">Licence</a></div>' +
      '</div><div class="foot-bot"><span>© ' + y + ' Aureline Systems. Aureline is the verification layer.</span><span>Built for the teams who have to be right the first time.</span></div>' +
      '</div></footer>';
  }

  document.addEventListener("DOMContentLoaded", function () {
    base = document.body.getAttribute("data-base") || "";
    var n = document.getElementById("nav-slot");
    var f = document.getElementById("footer-slot");
    if (n) n.outerHTML = nav();
    if (f) f.outerHTML = footer();
    var t = document.querySelector(".nav-toggle");
    if (t) t.onclick = function () {
      document.querySelector(".nav-links").classList.toggle("open");
    };
  });
})();
