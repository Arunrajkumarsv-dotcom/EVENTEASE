/**
 * EVENTEASE – GSAP + ScrollTrigger Editorial Motion Choreography
 * Respects prefers-reduced-motion accessibility settings.
 */

(function () {
  "use strict";

  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Preloader dismissal
  function initPreloader() {
    const preloader = document.getElementById("eePreloader");
    if (!preloader) return;

    const dismiss = () => preloader.classList.add("is-hidden");

    if (prefersReducedMotion) {
      dismiss();
      return;
    }

    if (document.readyState === "complete") {
      setTimeout(dismiss, 240);
    } else {
      window.addEventListener("load", () => setTimeout(dismiss, 280), { once: true });
      setTimeout(dismiss, 1200);
    }
  }

  // Navbar background & hairline transition on scroll
  function initNavbarTransition() {
    const navbar = document.getElementById("eeNavbar");
    if (!navbar) return;

    const updateNavbar = () => {
      if (window.scrollY > 24) {
        navbar.classList.add("navbar-scrolled");
      } else {
        navbar.classList.remove("navbar-scrolled");
      }
    };

    updateNavbar();
    window.addEventListener("scroll", updateNavbar, { passive: true });
  }

  // Smooth page transitions
  function initPageTransitions() {
    if (prefersReducedMotion) return;
    const overlay = document.getElementById("pageTransitionOverlay");
    if (!overlay) return;

    document.addEventListener("click", (event) => {
      const link = event.target.closest("a[href]");
      if (!link) return;
      const href = link.getAttribute("href");
      if (
        !href ||
        href.startsWith("#") ||
        href.startsWith("javascript:") ||
        link.target === "_blank" ||
        link.hasAttribute("download") ||
        link.dataset.noTransition === "true" ||
        event.metaKey ||
        event.ctrlKey
      ) {
        return;
      }

      const targetUrl = new URL(href, window.location.origin);
      if (targetUrl.origin !== window.location.origin) return;
      if (targetUrl.pathname === window.location.pathname && targetUrl.hash) return;

      event.preventDefault();
      overlay.classList.add("active");
      setTimeout(() => {
        window.location.href = targetUrl.href;
      }, 170);
    });
  }

  // Animated statistics counters
  function initStatCounters() {
    const counters = document.querySelectorAll("[data-counter]");
    if (!counters.length) return;

    const animateCounter = (el) => {
      if (el.dataset.counted === "true") return;
      el.dataset.counted = "true";

      const target = parseInt(el.dataset.counter || "0", 10);
      const suffix = el.dataset.suffix || "";

      if (prefersReducedMotion || target <= 0 || typeof window.gsap === "undefined") {
        el.textContent = target + suffix;
        return;
      }

      const obj = { val: 0 };
      gsap.to(obj, {
        val: target,
        duration: 1.35,
        ease: "power2.out",
        onUpdate: () => {
          el.textContent = Math.round(obj.val) + suffix;
        },
        onComplete: () => {
          el.textContent = target + suffix;
        },
      });
    };

    if ("IntersectionObserver" in window) {
      const observer = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting) {
              animateCounter(entry.target);
              observer.unobserve(entry.target);
            }
          });
        },
        { threshold: 0.2 }
      );
      counters.forEach((el) => observer.observe(el));
    } else {
      counters.forEach(animateCounter);
    }
  }

  // Split Hero Heading into letter-by-letter spans while preserving accent styling
  function splitHeroHeading() {
    const heading = document.querySelector(".hero-split-text");
    if (!heading || heading.dataset.splitDone === "true") return [];
    heading.dataset.splitDone = "true";

    const lines = heading.innerHTML.split(/<br\s*\/?>/i);
    heading.innerHTML = "";
    const chars = [];

    lines.forEach((lineHtml, lineIdx) => {
      const temp = document.createElement("div");
      temp.innerHTML = lineHtml.trim();
      const plainText = temp.textContent || "";
      const words = plainText.split(/\s+/);
      const isAccentLine = lineIdx === lines.length - 1 && lines.length > 1;

      words.forEach((word, wIdx) => {
        const wordSpan = document.createElement("span");
        wordSpan.className = "hero-word";
        if (isAccentLine) {
          wordSpan.classList.add("text-lime");
        }

        for (const ch of word) {
          const charSpan = document.createElement("span");
          charSpan.className = "hero-char";
          charSpan.textContent = ch;
          wordSpan.appendChild(charSpan);
          chars.push(charSpan);
        }

        heading.appendChild(wordSpan);
        if (wIdx < words.length - 1) {
          heading.appendChild(document.createTextNode(" "));
        }
      });

      if (lineIdx < lines.length - 1) {
        heading.appendChild(document.createElement("br"));
      }
    });

    return chars;
  }

  function initGSAPAnimations() {
    if (prefersReducedMotion || typeof window.gsap === "undefined") {
      return;
    }

    if (window.ScrollTrigger) {
      gsap.registerPlugin(ScrollTrigger);
    }

    // 1. Cinematic Hero Entrance & Letter-by-letter reveal
    const chars = splitHeroHeading();
    const heroTl = gsap.timeline({ delay: 0.1 });

    if (chars.length) {
      heroTl.from(chars, {
        y: 48,
        opacity: 0,
        duration: 0.65,
        stagger: 0.02,
        ease: "power3.out",
      });
    }

    if (document.querySelector(".hero-subtitle-anim")) {
      heroTl.from(
        ".hero-subtitle-anim",
        { y: 20, opacity: 0, duration: 0.55, ease: "power2.out" },
        "-=0.32"
      );
    }

    if (document.querySelector(".hero-cta-anim")) {
      heroTl.from(
        ".hero-cta-anim",
        { y: 16, opacity: 0, duration: 0.5, ease: "power2.out" },
        "-=0.3"
      );
    }

    if (document.querySelector(".hero-preview-anim")) {
      heroTl.from(
        ".hero-preview-anim",
        { y: 32, opacity: 0, duration: 0.75, stagger: 0.12, ease: "power3.out" },
        "-=0.45"
      );
    }

    // Subtle floating ticket
    gsap.utils.toArray(".float-slow").forEach((el) => {
      gsap.to(el, {
        y: -10,
        duration: 3.4,
        repeat: -1,
        yoyo: true,
        ease: "sine.inOut",
      });
    });

    if (!window.ScrollTrigger) return;

    // 2. Parallax photography on hero & detail banners
    gsap.utils.toArray(".parallax-photo").forEach((el) => {
      gsap.to(el, {
        yPercent: 14,
        ease: "none",
        scrollTrigger: {
          trigger: el.parentElement || el,
          start: "top bottom",
          end: "bottom top",
          scrub: true,
        },
      });
    });

    // 3. Scroll-linked kinetic typography
    gsap.utils.toArray(".scroll-linked-type").forEach((el, idx) => {
      gsap.fromTo(
        el,
        { xPercent: idx % 2 === 0 ? 4 : -8 },
        {
          xPercent: idx % 2 === 0 ? -12 : 4,
          ease: "none",
          scrollTrigger: {
            trigger: el,
            start: "top bottom",
            end: "bottom top",
            scrub: 1,
          },
        }
      );
    });

    // 4. Text masking reveals
    gsap.utils.toArray(".mask-reveal").forEach((el) => {
      gsap.from(el, {
        yPercent: 45,
        opacity: 0,
        duration: 0.75,
        ease: "power3.out",
        clearProps: "transform",
        scrollTrigger: {
          trigger: el,
          start: "top 88%",
          once: true,
        },
      });
    });

    // 5. Scroll-triggered section reveals
    gsap.utils.toArray(".reveal-section").forEach((section) => {
      gsap.from(section, {
        y: 30,
        opacity: 0,
        duration: 0.7,
        ease: "power3.out",
        clearProps: "transform",
        scrollTrigger: {
          trigger: section,
          start: "top 88%",
          once: true,
        },
      });
    });

    // 6. Image clipping transitions
    gsap.utils.toArray(".img-clip-reveal").forEach((media) => {
      gsap.fromTo(
        media,
        { clipPath: "inset(14% 0% 14% 0%)" },
        {
          clipPath: "inset(0% 0% 0% 0%)",
          duration: 0.85,
          ease: "power3.out",
          clearProps: "clipPath",
          scrollTrigger: {
            trigger: media,
            start: "top 88%",
            once: true,
          },
        }
      );
    });

    // 7. Staggered event appearance
    gsap.utils.toArray(".stagger-cards-grid").forEach((grid) => {
      const cards = grid.querySelectorAll(".stagger-card");
      if (!cards.length) return;
      gsap.from(cards, {
        y: 34,
        opacity: 0,
        duration: 0.6,
        stagger: 0.08,
        ease: "power3.out",
        clearProps: "transform",
        scrollTrigger: {
          trigger: grid,
          start: "top 86%",
          once: true,
        },
      });
    });

    // 8. Category rows stagger
    const catRows = document.querySelectorAll(".category-index-row");
    if (catRows.length) {
      gsap.from(catRows, {
        y: 22,
        opacity: 0,
        duration: 0.5,
        stagger: 0.05,
        ease: "power2.out",
        clearProps: "transform",
        scrollTrigger: {
          trigger: "#categories",
          start: "top 82%",
          once: true,
        },
      });
    }

    // 9. Pinned Horizontal Event Gallery Showcase
    const showcaseWrapper = document.getElementById("showcaseWrapper");
    const showcaseTrack = document.getElementById("showcaseTrack");
    if (showcaseWrapper && showcaseTrack && window.innerWidth >= 992) {
      const getScrollAmount = () => Math.max(0, showcaseTrack.scrollWidth - showcaseWrapper.clientWidth);
      if (getScrollAmount() > 40) {
        gsap.to(showcaseTrack, {
          x: () => -getScrollAmount(),
          ease: "none",
          scrollTrigger: {
            trigger: "#showcaseSection",
            start: "top 12%",
            end: () => `+=${getScrollAmount() + 260}`,
            pin: true,
            scrub: 1,
            invalidateOnRefresh: true,
          },
        });
      }
    }

    // 10. Section background transition (#080808 -> #111111)
    const contrastSection = document.getElementById("editorialStatsSection");
    if (contrastSection) {
      gsap.fromTo(
        contrastSection,
        { backgroundColor: "#080808" },
        {
          backgroundColor: "#111111",
          ease: "none",
          scrollTrigger: {
            trigger: contrastSection,
            start: "top 80%",
            end: "top 35%",
            scrub: true,
          },
        }
      );
    }

    // 11. Creative Footer Entrance
    const footerEls = document.querySelectorAll(".footer-reveal");
    if (footerEls.length) {
      gsap.from(footerEls, {
        y: 28,
        opacity: 0,
        duration: 0.65,
        stagger: 0.08,
        ease: "power2.out",
        clearProps: "transform",
        scrollTrigger: {
          trigger: ".ee-footer",
          start: "top 90%",
          once: true,
        },
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initPreloader();
    initNavbarTransition();
    initPageTransitions();
    initStatCounters();
    initGSAPAnimations();
  });
})();
