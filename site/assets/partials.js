/* Shared nav/footer so the brand name lives in exactly one place.
   Rendered synchronously on parse — the <h1>, <title> and meta tags in each
   page are still static HTML, so crawlers see real content without JS. */
(function () {
  var BRAND = "NOMINAL";
  var TAG = "Prove your hardware before you build it";

  var LOGO = '<svg viewBox="0 0 32 32" aria-hidden="true">' +
    '<rect width="32" height="32" rx="7" fill="#0b5cd5"/>' +
    '<path d="M8 10v12M24 10v12" stroke="#fff" stroke-width="2.2" stroke-linecap="round" opacity=".55"/>' +
    '<path d="M13 13.5h6v5h-6z" fill="#fff"/></svg>';

  // Read lazily: this script is loaded in <head>, so document.body does not
  // exist yet at parse time.
  var base = "";

  function nav() {
    return '<header class="nav"><div class="wrap nav-in">' +
      '<a class="logo" href="' + base + 'index.html">' + LOGO + BRAND + '</a>' +
      '<button class="nav-toggle" aria-label="Menu">☰</button>' +
      '<nav class="nav-links">' +
      '<a href="' + base + 'index.html#how">How it works</a>' +
      '<a href="' + base + 'docs/index.html">Docs</a>' +
      '<a href="' + base + 'blog/index.html">Blog</a>' +
      '<a href="' + base + 'pricing.html">Pricing</a>' +
      '<a class="btn btn-primary" href="' + base + 'pricing.html#download">Download free</a>' +
      '</nav></div></header>';
  }

  function footer() {
    var y = document.body.getAttribute("data-year") || "2026";
    return '<footer class="site"><div class="wrap">' +
      '<div class="foot-grid">' +
      '<div><a class="logo" href="' + base + 'index.html">' + LOGO + BRAND + '</a>' +
      '<p class="foot-blurb">' + TAG + '. Worst-case, RSS and Monte Carlo verification for ' +
      'analog, power, digital and RF design — running entirely on your own machine.</p>' +
      '<p class="foot-blurb"><span class="local-badge">' +
      '<svg viewBox="0 0 16 16"><path d="M4.5 7V5a3.5 3.5 0 1 1 7 0v2"/>' +
      '<rect x="3" y="7" width="10" height="6.5" rx="1.5"/></svg>No account, no cloud</span></p></div>' +
      '<div><h4>Product</h4>' +
      '<a href="' + base + 'index.html#how">How it works</a>' +
      '<a href="' + base + 'index.html#features">Features</a>' +
      '<a href="' + base + 'pricing.html">Pricing</a>' +
      '<a href="' + base + 'pricing.html#download">Download</a></div>' +
      '<div><h4>Learn</h4>' +
      '<a href="' + base + 'docs/index.html">Documentation</a>' +
      '<a href="' + base + 'docs/index.html#language">Language reference</a>' +
      '<a href="' + base + 'blog/index.html">Engineering blog</a>' +
      '<a href="' + base + 'docs/index.html#ci">Use in CI</a></div>' +
      '<div><h4>More</h4>' +
      '<a href="' + base + 'pricing.html#faq">FAQ</a>' +
      '<a href="' + base + 'pricing.html#licence">Licence</a>' +
      '<a href="mailto:hello@example.com">Contact</a></div>' +
      '</div><div class="foot-bot">' +
      '<span>© ' + y + ' ' + BRAND + '. All computation happens locally.</span>' +
      '<span>Built for engineers who have to be right the first time.</span>' +
      '</div></div></footer>';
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
