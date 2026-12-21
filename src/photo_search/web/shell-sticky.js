(() => {
  const header = document.querySelector(".app-workspace > .app-header");
  if (!header) return;

  const updateHeight = () => {
    const height = Math.ceil(header.getBoundingClientRect().height);
    document.documentElement.style.setProperty("--app-sticky-header-height", `${height}px`);
  };

  // Mirror only active top-level headings; media and navigation stay untouched.
  const pageTitle = document.getElementById("app-page-title");
  if (pageTitle) {
    const main = document.getElementById("main");
    const isPerson = Boolean(document.getElementById("pa-library"));
    const isPlace = Boolean(document.getElementById("panel-albums"));
    const sections = main ? Array.from(main.children).filter((node) => node.matches("section.view")) : [];
    const library = document.getElementById("pa-library");
    const libraryTitle = document.getElementById("pa-library-title");
    const headings = sections.map((section) => section.querySelector("h2"));
    const updateTitle = () => {
      let title = isPerson ? (library && !library.hidden && libraryTitle ? libraryTitle.textContent : "人物") : "地点相册";
      if (!isPerson && !isPlace) {
        const active = sections.find((section) => !section.hidden);
        const heading = active && active.querySelector("h2");
        title = heading && heading.classList.contains("sr-only") ? heading.textContent :
          (active && active.id === "view-detail" ? "图片详情" :
          (active && active.id === "view-photo-smart-collection" ? "智能照片合集" :
          (active && active.id === "view-photo-collection" ? "照片合集" : "全部照片")));
      }
      title = String(title || "").trim() || "全部照片";
      if (pageTitle.textContent !== title) pageTitle.textContent = title;
    };
    updateTitle();
    if (typeof MutationObserver === "function") {
      const titleObserver = new MutationObserver(updateTitle);
      sections.forEach((section) => titleObserver.observe(section, { attributes: true, attributeFilter: ["hidden"] }));
      if (library) titleObserver.observe(library, { attributes: true, attributeFilter: ["hidden"] });
      headings.concat(libraryTitle || []).filter(Boolean).forEach((heading) => titleObserver.observe(heading, { childList: true, characterData: true, subtree: true }));
    }
  }

  updateHeight();
  if (typeof ResizeObserver === "function") {
    const observer = new ResizeObserver(updateHeight);
    observer.observe(header);
  } else {
    window.addEventListener("resize", updateHeight, { passive: true });
    window.addEventListener("orientationchange", updateHeight, { passive: true });
  }
})();
