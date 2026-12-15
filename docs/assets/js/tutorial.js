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
        inputs: "DEM_YUCAO.tif (EPSG:9377, 10.0 m; 140.4–294.7 m s. n. m.)",
        outputs: "dem_filled.tif, red_drenaje.shp (28 599 tramos), flow_accumulation.tif, strahler_order.tif, pendientes_pct.tif, dem_relieve_realista.tif",
        summary: "Corrige depresiones (Wang & Liu, 0.01°; 7.65 % celdas rellenas), extrae red Strahler con suavizado Chaikin topológico (Δ ≤ 7.5 m) y hornea relieve RGBA + pendiente IGAC (%).",
      },
      {
        step: "Paso 2",
        title: "Delimitación de Cuenca",
        inputs: "dem_filled.tif + red_drenaje.shp + punto cierre puente Río Yucao",
        outputs: "cuenca_delimitada.shp (2306.59 km²), punto_drenaje.shp, pendientes_cuenca_pct.tif",
        summary: "Aplica snap guiado anti-confluencia, delimita el área aportante D8 (2306.59 km², orden Strahler 6) y prepara el recorte exacto. Re-delimitar reinicia limpiamente Pasos 3–7.",
      },
      {
        step: "Paso 3",
        title: "Cobertura, CN y Rugosidad 2D",
        inputs: "cuenca_delimitada.shp + pendientes_cuenca_pct.tif + ESA WorldCover 10 m + OSM",
        outputs: "cobertura_cuenca.shp (8 clases CLC), coeficiente_escorrentia_c.shp, rugosidad_manning.shp + tablas Iber/HEC-RAS, reporte_cobertura_clc.html",
        summary: "Mapea cobertura híbrida 10 m (76.2 % pastos, 22.0 % bosque; H'=0.625), calcula CN(HSG B)=59.95, C(Tr) Suárez (0.307–0.566) y Manning 2D editable (n̄=0.054, Ks=18.6).",
      },
      {
        step: "Paso 4",
        title: "Morfometría, S–A y Urbano",
        inputs: "cuenca_delimitada.shp + red_drenaje_cuenca.shp (7169 cauces) + dem_cuenca.tif + CN",
        outputs: "cauce_principal.shp (145.2 km), 55 parámetros, curva S–A, mapa W(x), 11 métodos Tc filtrados, reporte_morfometrico.html",
        summary: "Cuantifica forma alargada (Kc=1.97, Ff=0.304), cauce meándrico (Si=1.67, S_TS=0.042 %, contraste ladera/cauce 129:1), Tc mediano en dominio=3867.8 min (4/11) y red urbana/mixta.",
      },
      {
        step: "Paso 5",
        title: "Estaciones, QA/QC, Isoyetas e IDF",
        inputs: "cuenca_delimitada.shp + CNE IDEAM + DHIME (7 estaciones; 35185010 excluida manualmente)",
        outputs: "thiessen_cuenca_final.gpkg (5 activas), isoyetas TPS (Tr=2–500), IDF duales, reporte_hidrologico_ideam.html",
        summary: "Descarta por QC (>15 %) a Bajo Nare y Las Margaritas, amplía la ventana común (8→17 a), aplica FRA=0.9124 (OMM-168) → P24h(100)=151.22 mm e IDF Campos/Bell e INVIAS R4.",
      },
      {
        step: "Paso 6",
        title: "Caudales, HU y Semi-distribuido",
        inputs: "Área, Tc, CN, C(Tr), curva t–A real del MDE, Manning n e IDF (Paso 5)",
        outputs: "caudal_racional_salida.shp, subcuencas_hechms.shp, .basin HEC-HMS, CSV Q(t), reporte_caudales_diseno.html",
        summary: "Descarta métodos directos (A > 2.5 km²), adopta HU Clark MDE (Q100=539.7 m³/s, Vol=307.5 hm³), evalúa subdivisión (5/12) y simula 5 subcuencas DAG (871.9 m³/s, alerta de planicie).",
      },
      {
        step: "Paso 7 (Opc.)",
        title: "Calibración Hidrométrica",
        inputs: "CAUDAL_MAX_MENSUAL (35127020 Campamento Yucao, 1980–2023) + salidas Paso 6",
        outputs: "AFH 11 dist. + IC-95 %, métricas Moriasi/Gupta, CN y Clark R calibrados, Sección 9 HTML",
        summary: "Detecta temporalidad mensual (41 años válidos, Gumbel Q100=515.1 m³/s [432–613], Pettitt 1989). Valida HU Clark calibrado: PBIAS=+0.2 %, KGE=0.909, NSE=0.977, 6/6 en IC-95 %.",
      },
    ],
    en: [
      {
        step: "Step 1",
        title: "Drainage Network & Relief",
        inputs: "DEM_YUCAO.tif (EPSG:9377, 10.0 m; 140.4–294.7 m a.s.l.)",
        outputs: "dem_filled.tif, red_drenaje.shp (28,599 links), flow_accumulation.tif, strahler_order.tif, pendientes_pct.tif, dem_relieve_realista.tif",
        summary: "Fills depressions (Wang & Liu, 0.01°; 7.65% modified cells), extracts Strahler network with topology-preserving Chaikin smoothing (Δ ≤ 7.5 m), and bakes RGBA relief + IGAC slope (%).",
      },
      {
        step: "Step 2",
        title: "Watershed Delineation",
        inputs: "dem_filled.tif + red_drenaje.shp + Yucao River bridge outlet point",
        outputs: "cuenca_delimitada.shp (2306.59 km²), punto_drenaje.shp, pendientes_cuenca_pct.tif",
        summary: "Applies guided anti-confluence snapping, delineates D8 contributing area (2306.59 km², Strahler order 6), and clips layers. Re-delineating cleanly resets downstream Steps 3–7.",
      },
      {
        step: "Step 3",
        title: "Cover, CN & 2D Roughness",
        inputs: "cuenca_delimitada.shp + pendientes_cuenca_pct.tif + ESA WorldCover 10 m + OSM",
        outputs: "cobertura_cuenca.shp (8 CLC classes), coeficiente_escorrentia_c.shp, rugosidad_manning.shp + Iber/HEC-RAS tables, reporte_cobertura_clc.html",
        summary: "Maps 10 m hybrid land cover (76.2% pasture, 22.0% forest; H'=0.625), derives CN(HSG B)=59.95, Suárez C(Tr) (0.307–0.566), and editable 2D Manning n (n̄=0.054, Ks=18.6).",
      },
      {
        step: "Step 4",
        title: "Morphometry, S–A & Urban",
        inputs: "cuenca_delimitada.shp + red_drenaje_cuenca.shp (7,169 streams) + dem_cuenca.tif + CN",
        outputs: "cauce_principal.shp (145.2 km), 55 parameters, S–A curve, W(x) map, 11 domain-filtered Tc equations, reporte_morfometrico.html",
        summary: "Quantifies elongated shape (Kc=1.97, Ff=0.304), meandering channel (Si=1.67, S_TS=0.042%, 129:1 hillslope/channel ratio), in-domain median Tc=3867.8 min (4/11), and urban/mixed networks.",
      },
      {
        step: "Step 5",
        title: "Stations, QA/QC, Isohyets & IDF",
        inputs: "cuenca_delimitada.shp + CNE IDEAM + DHIME (7 gauges; 35185010 manually excluded)",
        outputs: "thiessen_cuenca_final.gpkg (5 active), TPS isohyets (Tr=2–500), dual IDF curves, reporte_hidrologico_ideam.html",
        summary: "Rejects Bajo Nare & Las Margaritas (>15% missing), expands concurrent window (8→17 yr), applies WMO-168 ARF=0.9124 → P24h(100)=151.22 mm, and builds Campos/Bell & INVIAS R4 IDF.",
      },
      {
        step: "Step 6",
        title: "Floods, UH & Semi-Distributed",
        inputs: "Area, Tc, CN, C(Tr), real DEM time–area curve, Manning n & IDF (Step 5)",
        outputs: "caudal_racional_salida.shp, subcuencas_hechms.shp, HEC-HMS .basin, Q(t) CSV, reporte_caudales_diseno.html",
        summary: "Discards direct methods (A > 2.5 km²), adopts DEM Clark IUH (Q100=539.7 m³/s, Vol=307.5 hm³), scores subdivision (5/12), and runs 5-subbasin DAG routing (871.9 m³/s, floodplain alert).",
      },
      {
        step: "Step 7 (Opt.)",
        title: "Hydrometric Calibration",
        inputs: "CAUDAL_MAX_MENSUAL (35127020 Campamento Yucao, 1980–2023) + Step 6 results",
        outputs: "11-dist. flood FFA + 95% CI, Moriasi/Gupta metrics, calibrated CN & Clark R, Section 9 HTML",
        summary: "Auto-detects monthly max series (41 valid yr, Gumbel Q100=515.1 m³/s [432–613], Pettitt 1989). Validates calibrated Clark IUH: PBIAS=+0.2%, KGE=0.909, NSE=0.977, 6/6 inside 95% CI.",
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
