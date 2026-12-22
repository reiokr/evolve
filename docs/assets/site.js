/* Evolve — veebisaidi väike interaktiivsus. Ei sõltuvusi, fail-open. */
(function () {
  "use strict";

  var root = document.documentElement;
  root.classList.add("js");

  var reduceMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // ————— Päise varjustus kerimisel —————
  var header = document.querySelector(".site-head");
  function onScrollHeader() {
    if (!header) return;
    header.classList.toggle("is-scrolled", window.scrollY > 8);
  }
  onScrollHeader();

  // ————— Mobiilinavigatsioon —————
  var toggle = document.querySelector(".nav-toggle");
  var nav = document.getElementById("site-nav");
  if (toggle && nav && header) {
    var label = toggle.querySelector(".nav-toggle-label");
    function setNav(open) {
      header.classList.toggle("nav-open", open);
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      if (label) label.textContent = open ? "Sulge" : "Menüü";
    }
    toggle.addEventListener("click", function () {
      setNav(!header.classList.contains("nav-open"));
    });
    nav.addEventListener("click", function (event) {
      if (event.target.closest("a")) setNav(false);
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && header.classList.contains("nav-open")) {
        setNav(false);
        toggle.focus();
      }
    });
    document.addEventListener("click", function (event) {
      if (!header.classList.contains("nav-open")) return;
      if (!header.contains(event.target)) setNav(false);
    });
    window.addEventListener("resize", function () {
      if (window.innerWidth > 900 && header.classList.contains("nav-open")) setNav(false);
    });
  }

  // ————— Ilmumisanimatsioonid (reveal) —————
  var revealNodes = Array.prototype.slice.call(document.querySelectorAll(".reveal"));
  if (revealNodes.length) {
    if (reduceMotion || !("IntersectionObserver" in window)) {
      revealNodes.forEach(function (node) { node.classList.add("in"); });
    } else {
      var revealObserver = new IntersectionObserver(function (entries, observer) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          entry.target.classList.add("in");
          observer.unobserve(entry.target);
        });
      }, { rootMargin: "0px 0px -7% 0px", threshold: 0.08 });
      revealNodes.forEach(function (node) {
        // Esimesel ekraanil olevad elemendid saavad kohe nähtavaks.
        var rect = node.getBoundingClientRect();
        if (rect.top < window.innerHeight * 0.95) {
          node.classList.add("in");
        } else {
          revealObserver.observe(node);
        }
      });
    }
  }

  // ————— Kopeerimisnupud terminalis —————
  var copyStateNodes = Array.prototype.slice.call(document.querySelectorAll(".copy-state"));
  var copyTimers = new WeakMap();

  function announceCopy(text) {
    copyStateNodes.forEach(function (node) { node.textContent = text; });
  }

  function fallbackCopy(text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
    document.body.removeChild(area);
    return ok ? Promise.resolve() : Promise.reject(new Error("copy failed"));
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(text).catch(function () { return fallbackCopy(text); });
    }
    try { return fallbackCopy(text); } catch (err) { return Promise.reject(err); }
  }

  Array.prototype.slice.call(document.querySelectorAll(".copy")).forEach(function (button) {
    button.addEventListener("click", function () {
      var block = button.closest(".term-block");
      var code = block ? block.querySelector("pre code") : null;
      var text = code ? code.textContent.replace(/\s+$/, "") : (button.getAttribute("data-copy") || "");
      if (!text) return;
      var original = button.textContent;
      copyText(text).then(function () {
        button.classList.add("is-copied");
        button.textContent = "Kopeeritud";
        announceCopy("Kopeeritud lõikelauale");
      }).catch(function () {
        button.textContent = "Ei õnnestunud";
        announceCopy("Kopeerimine ebaõnnestus");
      }).then(function () {
        clearTimeout(copyTimers.get(button));
        copyTimers.set(button, setTimeout(function () {
          button.classList.remove("is-copied");
          button.textContent = original;
          announceCopy("");
        }, 1700));
      });
    });
  });

  // ————— Aktiivne samm töövoo lõimel —————
  var steps = Array.prototype.slice.call(document.querySelectorAll(".steps .step"));
  if (steps.length) {
    var stepTicking = false;
    function updateActiveStep() {
      stepTicking = false;
      var focusY = window.innerHeight * 0.42;
      var best = null;
      var bestDist = Infinity;
      steps.forEach(function (step) {
        var rect = step.getBoundingClientRect();
        if (rect.bottom < 0 || rect.top > window.innerHeight) return;
        var center = rect.top + Math.min(rect.height, 150) * 0.5;
        var dist = Math.abs(center - focusY);
        if (dist < bestDist) { bestDist = dist; best = step; }
      });
      steps.forEach(function (step) { step.classList.toggle("is-active", step === best); });
    }
    function requestActiveStep() {
      if (stepTicking) return;
      stepTicking = true;
      window.requestAnimationFrame(updateActiveStep);
    }
    window.addEventListener("scroll", function () {
      onScrollHeader();
      requestActiveStep();
    }, { passive: true });
    window.addEventListener("resize", requestActiveStep);
    updateActiveStep();
  } else {
    window.addEventListener("scroll", onScrollHeader, { passive: true });
  }
})();
