/* ============================================================================
   HydroTorrens Interactive Manual — Client-Side Controller
   Zero external dependencies | Bilingual ES/EN | Deep-link ?lang= & #step-N
   ============================================================================ */
(function () {
  "use strict";

  const PIPELINE_STEPS = {
    es: [
      {
        step: "Paso 1",
        title: "Red Hídrica y Relieve",
        inputs: "DEM_30M.tif (EPSG:9377, 30.8 m)",
        outputs: "dem_filled.tif, red_drenaje.shp, flow_accumulation.tif, strahler_order.tif, pendientes_pct.tif, dem_relieve_realista.tif",
        summary: "Corrige depresiones (Wang & Liu, 0.01°), deriva red Strahler (umbral 4) con suavizado Chaikin topológico y genera relieve RGB + pendiente porcentual.",
      },
      {
        step: "Paso 2",
        title: "Delimitación de Cuenca",
        inputs: "dem_filled.tif + red_drenaje.shp + punto de cierre",
        outputs: "cuenca_delimitada.shp (350.41 km²), punto_drenaje.shp, pendientes_cuenca_pct.tif, red_drenaje_cuenca.shp",
        summary: "Aplica snap guiado anti-confluencia, delimita el área aportante D8 (350.41 km², orden Strahler 6) y recorta automáticamente todos los rásteres y cauces.",
      },
      {
        step: "Paso 3",
        title: "Cobertura, CN y C(Tr)",
        inputs: "cuenca_delimitada.shp + pendientes_cuenca_pct.tif + ESA WorldCover 10 m + OSM",
        outputs: "cobertura_cuenca.shp (8 clases CLC), coeficiente_escorrentia_c.shp, reporte_cobertura_clc.html",
        summary: "Genera cobertura híbrida 10 m + OSM homologada a CLC Nivel 3, calcula CN ponderado (72.66 en HSG C) y matriz C(Tr) Suárez (0.312–0.571) heredada a Pasos 4 y 6.",
      },
      {
        step: "Paso 4",
        title: "Morfometría, S–A y Tc",
        inputs: "cuenca_delimitada.shp + red_drenaje_cuenca.shp + dem_cuenca.tif + CN",
        outputs: "cauce_principal.shp, 55 parámetros (7 grupos), curva S–A, mapa W(x), reporte_morfometrico.html",
        summary: "Calcula forma (Kc=2.55, Ff=0.117), relieve (HI=0.138), curva S–A (Flint R²=0.983), 11 métodos de Tc (mediana 1351.1 min) y soporte urbano/mixto.",
      },
      {
        step: "Paso 5",
        title: "Estaciones, QA/QC e IDF",
        inputs: "cuenca_delimitada.shp + CNE IDEAM + descargaDhime.csv (7 estaciones)",
        outputs: "thiessen_cuenca_final.gpkg (6 activas), isoyetas IDW, curvas IDF duales, reporte_hidrologico_ideam.html",
        summary: "Descarta automáticamente Yaguarito (23.8% > 15% faltantes), amplía la ventana común de 12 a 18 años, aplica FRA=0.9350 (WMO-168) y deriva IDF Campos-Bell e INVIAS R4.",
      },
      {
        step: "Paso 6",
        title: "Caudales e Hidrogramas",
        inputs: "Área, Tc, CN, C(Tr), curva tiempo–área MDE e IDF (Paso 5)",
        outputs: "caudal_racional_salida.shp, CSV Q(t) HEC-RAS/Iber, reporte_caudales_diseno.html",
        summary: "Detecta A=350.41 km² > 2.5 km² (descarta Racional para diseño) y adopta HU Clark MDE (Q100=421.1 m³/s, Vol=71.38 hm³) contrastado con Snyder (528.1) y SCS (733.0).",
      },
    ],
    en: [
      {
        step: "Step 1",
        title: "Drainage Network & Relief",
        inputs: "DEM_30M.tif (EPSG:9377, 30.8 m)",
        outputs: "dem_filled.tif, red_drenaje.shp, flow_accumulation.tif, strahler_order.tif, pendientes_pct.tif, dem_relieve_realista.tif",
        summary: "Conditions depressions (Wang & Liu, 0.01°), extracts Strahler network (threshold 4) with topology-preserving Chaikin smoothing, and creates RGB shaded relief + percent slope.",
      },
      {
        step: "Step 2",
        title: "Watershed Delineation",
        inputs: "dem_filled.tif + red_drenaje.shp + outlet pour point",
        outputs: "cuenca_delimitada.shp (350.41 km²), punto_drenaje.shp, pendientes_cuenca_pct.tif, red_drenaje_cuenca.shp",
        summary: "Applies guided anti-confluence snapping, delineates D8 contributing area (350.41 km², Strahler order 6), and automatically clips all rasters and channels.",
      },
      {
        step: "Step 3",
        title: "Land Cover, CN & C(Tr)",
        inputs: "cuenca_delimitada.shp + pendientes_cuenca_pct.tif + ESA WorldCover 10 m + OSM",
        outputs: "cobertura_cuenca.shp (8 CLC classes), coeficiente_escorrentia_c.shp, reporte_cobertura_clc.html",
        summary: "Builds 10 m + OSM hybrid land cover mapped to CLC Level 3, computes weighted CN (72.66 in HSG C) and Suárez C(Tr) matrix (0.312–0.571) inherited by Steps 4 and 6.",
      },
      {
        step: "Step 4",
        title: "Morphometry, S–A & Tc",
        inputs: "cuenca_delimitada.shp + red_drenaje_cuenca.shp + dem_cuenca.tif + CN",
        outputs: "cauce_principal.shp, 55 parameters (7 groups), S–A curve, W(x) map, reporte_morfometrico.html",
        summary: "Computes shape (Kc=2.55, Ff=0.117), relief (HI=0.138), S–A curve (Flint R²=0.983), 11 Tc equations (median 1351.1 min), plus urban/mixed stormwater hydraulics.",
      },
      {
        step: "Step 5",
        title: "Stations, QA/QC & IDF",
        inputs: "cuenca_delimitada.shp + CNE IDEAM + descargaDhime.csv (7 gauges)",
        outputs: "thiessen_cuenca_final.gpkg (6 active), IDW isohyets, dual IDF curves, reporte_hidrologico_ideam.html",
        summary: "Automatically rejects Yaguarito (23.8% > 15% missing), expands concurrent window from 12 to 18 yr, applies WMO-168 ARF=0.9350, and derives Campos-Bell and INVIAS R4 IDF.",
      },
      {
        step: "Step 6",
        title: "Design Floods & Hydrographs",
        inputs: "Area, Tc, CN, C(Tr), DEM time–area curve & IDF (Step 5)",
        outputs: "caudal_racional_salida.shp, Q(t) CSV HEC-RAS/Iber, reporte_caudales_diseno.html",
        summary: "Flags A=350.41 km² > 2.5 km² (Rational out of domain) and adopts DEM Clark IUH (Q100=421.1 m³/s, Vol=71.38 hm³) cross-checked against Snyder (528.1) and SCS (733.0).",
      },
    ],
  };

  let currentLang = "es";
  let activePipeIdx = 0;

  function detectInitialLang() {
    try {
      const params = new URLSearchParams(window.location.search);
      const q = (params.get("lang") || "").toLowerCase();
      if (q === "en" || q === "es") return q;
      const saved = window.localStorage.getItem("hydrotorrens_manual_lang");
      if (saved === "en" || saved === "es") return saved;
    } catch (_e) {
      // Ignore storage errors in restricted file:// contexts
    }
    return "es";
  }

  function applyLanguage(lang) {
    currentLang = lang === "en" ? "en" : "es";
    document.documentElement.lang = currentLang;

    // Toggle all bilingual inline/block nodes
    document.querySelectorAll("[data-lang]").forEach(function (el) {
      const target = el.getAttribute("data-lang");
      el.hidden = target !== currentLang;
    });

    // Update bilingual placeholders & aria labels
    document.querySelectorAll("[data-ph-es]").forEach(function (el) {
      el.placeholder = currentLang === "en" ? el.getAttribute("data-ph-en") : el.getAttribute("data-ph-es");
    });

    // Swap UI screenshots dynamically between ES and EN captures
    document.querySelectorAll("img[data-src-en]").forEach(function (img) {
      const nextSrc = currentLang === "en" ? img.getAttribute("data-src-en") : img.getAttribute("data-src-es");
      if (nextSrc && img.getAttribute("src") !== nextSrc) {
        img.setAttribute("src", nextSrc);
      }
    });

    // Update page title & button text
    document.title =
      currentLang === "en"
        ? "HydroTorrens — Interactive Step-by-Step User Manual (QGIS 4)"
        : "HydroTorrens — Manual Interactivo Paso a Paso (QGIS 4)";

    const langBtn = document.getElementById("btnLangToggle");
    if (langBtn) {
      langBtn.textContent = currentLang === "en" ? "EN ⇄ ES" : "ES ⇄ EN";
      langBtn.setAttribute(
        "aria-label",
        currentLang === "en" ? "Switch manual language to Spanish" : "Cambiar idioma del manual a inglés"
      );
    }

    renderPipelineDetail(activePipeIdx);
    filterTroubleshooting();

    try {
      window.localStorage.setItem("hydrotorrens_manual_lang", currentLang);
    } catch (_e) {
      // No-op
    }
  }

  function renderPipelineDetail(idx) {
    activePipeIdx = idx;
    const list = PIPELINE_STEPS[currentLang] || PIPELINE_STEPS.es;
    const item = list[idx] || list[0];

    document.querySelectorAll(".pipe-node").forEach(function (btn, i) {
      const selected = i === idx;
      btn.classList.toggle("is-selected", selected);
      btn.setAttribute("aria-pressed", selected ? "true" : "false");
    });

    const elIn = document.getElementById("pipeDetailInputs");
    const elOut = document.getElementById("pipeDetailOutputs");
    const elSum = document.getElementById("pipeDetailSummary");
    if (elIn) elIn.textContent = item.inputs;
    if (elOut) elOut.textContent = item.outputs;
    if (elSum) elSum.textContent = item.summary;
  }

  function initSwitchers() {
    document.querySelectorAll("[data-switcher]").forEach(function (container) {
      const buttons = container.querySelectorAll(".switch-btn");
      const panels = container.querySelectorAll(".switch-panel");
      buttons.forEach(function (btn) {
        btn.addEventListener("click", function () {
          const targetId = btn.getAttribute("data-target");
          buttons.forEach(function (b) {
            const active = b === btn;
            b.classList.toggle("is-active", active);
            b.setAttribute("aria-selected", active ? "true" : "false");
          });
          panels.forEach(function (p) {
            p.hidden = p.id !== targetId;
          });
        });
      });
    });
  }

  function filterTroubleshooting() {
    const input = document.getElementById("troubleSearch");
    const activeBtn = document.querySelector("#troubleFilterBar .switch-btn.is-active");
    const stepFilter = activeBtn ? activeBtn.getAttribute("data-step-filter") : "all";
    const query = (input ? input.value : "").trim().toLowerCase();

    let visibleCount = 0;
    document.querySelectorAll(".trouble-item").forEach(function (card) {
      const cardStep = card.getAttribute("data-step") || "all";
      const matchStep = stepFilter === "all" || cardStep === stepFilter;
      const text = (card.textContent || "").toLowerCase();
      const matchQuery = !query || text.indexOf(query) !== -1;
      const show = matchStep && matchQuery;
      card.hidden = !show;
      if (show) visibleCount += 1;
    });

    const empty = document.getElementById("troubleEmpty");
    if (empty) {
      empty.hidden = visibleCount > 0;
    }
  }

  function initTroubleshooting() {
    const input = document.getElementById("troubleSearch");
    if (input) {
      input.addEventListener("input", filterTroubleshooting);
    }
    document.querySelectorAll("#troubleFilterBar .switch-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        document.querySelectorAll("#troubleFilterBar .switch-btn").forEach(function (b) {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", active ? "true" : "false");
        });
        filterTroubleshooting();
      });
    });
  }

  function initLightbox() {
    const modal = document.getElementById("lightbox");
    const imgEl = document.getElementById("lightboxImg");
    const capEl = document.getElementById("lightboxCaption");
    const closeBtn = document.getElementById("lightboxClose");
    let lastTrigger = null;

    if (!modal || !imgEl || !closeBtn) return;

    function openLightbox(src, caption, trigger) {
      lastTrigger = trigger || null;
      imgEl.src = src;
      imgEl.alt = caption || "";
      if (capEl) capEl.textContent = caption || "";
      modal.hidden = false;
      closeBtn.focus();
    }

    function closeLightbox() {
      modal.hidden = true;
      imgEl.src = "";
      if (lastTrigger && typeof lastTrigger.focus === "function") {
        lastTrigger.focus();
      }
    }

    document.querySelectorAll(".fig-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const img = btn.querySelector("img");
        const fig = btn.closest("figure");
        const capNode = fig ? fig.querySelector("figcaption [data-lang='" + currentLang + "']") || fig.querySelector("figcaption") : null;
        if (img) {
          openLightbox(img.getAttribute("src"), capNode ? capNode.textContent.trim() : img.alt, btn);
        }
      });
    });

    closeBtn.addEventListener("click", closeLightbox);
    modal.addEventListener("click", function (ev) {
      if (ev.target === modal) closeLightbox();
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape" && !modal.hidden) closeLightbox();
    });
  }

  function initScrollTracking() {
    const progressEl = document.getElementById("readingProgress");
    const tocLinks = Array.from(document.querySelectorAll(".toc-link"));
    const sections = tocLinks
      .map(function (a) {
        const id = (a.getAttribute("href") || "").replace(/^#/, "");
        return document.getElementById(id);
      })
      .filter(Boolean);

    function onScroll() {
      if (progressEl) {
        const doc = document.documentElement;
        const max = Math.max(1, doc.scrollHeight - doc.clientHeight);
        const pct = Math.min(100, Math.max(0, (window.scrollY / max) * 100));
        progressEl.style.width = pct.toFixed(1) + "%";
      }
    }

    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();

    if ("IntersectionObserver" in window && sections.length > 0) {
      const obs = new IntersectionObserver(
        function (entries) {
          entries.forEach(function (entry) {
            if (entry.isIntersecting) {
              const id = entry.target.id;
              tocLinks.forEach(function (a) {
                a.classList.toggle("is-active", a.getAttribute("href") === "#" + id);
              });
            }
          });
        },
        { rootMargin: "-15% 0px -70% 0px", threshold: 0 }
      );
      sections.forEach(function (sec) {
        obs.observe(sec);
      });
    }
  }

  function initMobileToc() {
    const btn = document.getElementById("btnMobileToc");
    const rail = document.getElementById("tocRail");
    if (!btn || !rail) return;

    btn.addEventListener("click", function () {
      const open = rail.classList.toggle("is-open");
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    });

    rail.querySelectorAll(".toc-link").forEach(function (a) {
      a.addEventListener("click", function () {
        rail.classList.remove("is-open");
        btn.setAttribute("aria-expanded", "false");
      });
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    const langBtn = document.getElementById("btnLangToggle");
    if (langBtn) {
      langBtn.addEventListener("click", function () {
        applyLanguage(currentLang === "es" ? "en" : "es");
      });
    }

    document.querySelectorAll(".pipe-node").forEach(function (btn, idx) {
      btn.addEventListener("click", function () {
        renderPipelineDetail(idx);
      });
    });

    initSwitchers();
    initTroubleshooting();
    initLightbox();
    initScrollTracking();
    initMobileToc();
    applyLanguage(detectInitialLang());
  });
})();
