() => {
  // 디자인이 밝은 화면 하나뿐이라, 어두운 모드에서는 답변이 바탕에 묻힌다.
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const stayLight = () => document.body.classList.remove("dark");
  stayLight();
  dark.addEventListener("change", () => setTimeout(stayLight));

  let selected = null; // 인용 번호를 눌러 고른 출처의 요소 ID

  const narrow = window.matchMedia("(max-width: 900px)");
  const mobile = window.matchMedia("(max-width: 600px)");
  const panel = () => document.querySelector(".sidebar.right");
  const closePanel = (item) => item?.querySelector(".toggle-button").click();
  const fitPanels = () => {
    // 휴대폰에서는 채팅 폭을 유지하고 필요한 탭만 위에 띄운다.
    document.querySelector(".sidebar-parent")?.classList.toggle("compact", mobile.matches);
    const rooms = document.querySelector(".sidebar:not(.right).open");
    if (mobile.matches || (narrow.matches && panel()?.classList.contains("open"))) {
      closePanel(rooms);
    }
  };
  narrow.addEventListener("change", fitPanels);
  mobile.addEventListener("change", fitPanels);
  fitPanels();

  const openPanel = () => {
    if (!panel().classList.contains("open")) {
      panel().querySelector(".toggle-button").click();
    }
  };

  // 채팅의 스크롤 영역 밖에서도 보이도록 미리보기 하나를 화면에 고정한다.
  const citation = 'a[href*="#source-S"]';
  const preview = document.createElement("div");
  preview.id = "source-preview";
  preview.setAttribute("role", "tooltip");
  preview.hidden = true;
  document.body.append(preview);
  let activeLink = null;
  const hidePreview = () => {
    activeLink?.removeAttribute("aria-describedby");
    activeLink = null;
    preview.hidden = true;
  };
  const showPreview = (event) => {
    const link = event.target.closest(citation);
    if (!link || event.pointerType === "touch" || link === activeLink) return;
    const source = document.getElementById(link.hash.slice(1));
    if (!source) return;
    hidePreview();
    activeLink = link;
    const position = document.createElement("small");
    position.textContent = source.querySelector("small").textContent;
    const number = source.querySelector("b").textContent;
    preview.replaceChildren(`[${number}] ${source.querySelector("span").textContent}`, position);
    preview.hidden = false;
    link.setAttribute("aria-describedby", preview.id);

    const rect = link.getBoundingClientRect();
    const gap = 8;
    const left = rect.left + (rect.width - preview.offsetWidth) / 2;
    const rightLimit = window.innerWidth - preview.offsetWidth - 12;
    preview.style.left = `${Math.max(12, Math.min(left, rightLimit))}px`;
    const above = rect.top - preview.offsetHeight - gap;
    const bottomLimit = window.innerHeight - preview.offsetHeight - gap;
    const top = above > gap ? above : Math.min(rect.bottom + gap, bottomLimit);
    preview.style.top = `${Math.max(gap, top)}px`;
  };
  document.addEventListener("pointerover", showPreview);
  document.addEventListener("focusin", showPreview);
  document.addEventListener("pointerout", (event) => {
    if (activeLink?.contains(event.target)) hidePreview();
  });
  document.addEventListener("focusout", hidePreview);
  document.addEventListener("scroll", hidePreview, true);
  window.addEventListener("resize", hidePreview);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hidePreview();
  });

  // 현재 표시 중인 근거를 다시 조회하지 않고 확대한다.
  const viewer = document.createElement("dialog");
  viewer.id = "source-viewer";
  viewer.setAttribute("aria-label", "출처 크게 보기");
  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "닫기";
  close.addEventListener("click", () => viewer.close());
  const body = document.createElement("div");
  viewer.append(close, body);
  document.body.append(viewer);
  viewer.addEventListener("click", (event) => {
    if (event.target === viewer) viewer.close();
    if (event.target.matches(".viewer-image")) viewer.classList.toggle("actual-size");
  });
  viewer.addEventListener("close", () => {
    body.replaceChildren();
    viewer.classList.remove("actual-size");
  });

  const enlarge = (button) => {
    const isImage = button.matches(".zoom-image");
    const container = button.closest(".inline-source, #sources");
    let original = button;
    if (isImage) original = button.querySelector("img");
    if (button.matches(".zoom-markdown")) {
      original = container.querySelector(".source-grid-wrap, .md");
    }
    if (!original) return;
    const copy = original.cloneNode(true);
    body.classList.toggle("viewer-markdown", !isImage);
    if (isImage) copy.classList.add("viewer-image");
    if (copy.classList.contains("source-grid-wrap")) copy.classList.add("viewer-markdown");
    body.replaceChildren(copy);
    viewer.showModal();
    viewer.scrollTo(0, 0);
  };

  // 검색어가 남아 있으면 고른 출처가 숨겨질 수 있다.
  const clearSearch = () => {
    const search = document.querySelector("#find input, #find textarea");
    if (search.value) {
      search.value = "";
      search.dispatchEvent(new Event("input", { bubbles: true }));
    }
  };

  const scrollToSelected = (id, tries = 50) => {
    if (id !== selected) return;
    const item = document.getElementById(id);
    if (item && !item.hidden) {
      const button = item.querySelector(".source-heading");
      if (button.getAttribute("aria-expanded") !== "true") button.click();
      panel().querySelector(".sidebar-content").scrollTop = 0;
    } else if (tries) {
      setTimeout(() => scrollToSelected(id, tries - 1), 100);
    }
  };

  document.addEventListener(
    "click",
    (event) => {
      if (viewer.contains(event.target)) return;
      const toggle = event.target.closest(".sidebar .toggle-button");
      if (
        narrow.matches &&
        toggle &&
        !toggle.closest(".sidebar").classList.contains("open")
      ) {
        closePanel(document.querySelector(".sidebar.open"));
      }
      hidePreview();
      const link = event.target.closest(citation);
      if (link) {
        event.preventDefault();
        event.stopPropagation();
        selected = link.hash.slice(1);
        openPanel();
        clearSearch();
        scrollToSelected(selected);
      } else if (event.target.closest("#open-src")) {
        openPanel();
      } else if (event.target.closest(".zoom-image, .zoom-markdown, #chat .mermaid")) {
        enlarge(event.target.closest(".zoom-image, .zoom-markdown, #chat .mermaid"));
      } else if (event.target.closest(".source-heading")) {
        const button = event.target.closest(".source-heading");
        selected = button.getAttribute("aria-expanded") === "true" ? null : button.parentElement.id;
        if (selected) panel().querySelector(".sidebar-content").scrollTop = 0;
      } else if (event.target.closest("#rooms, #new")) {
        selected = null; // 다른 방의 같은 번호가 표시되지 않게 한다.
        if (mobile.matches) closePanel(document.querySelector(".sidebar.open"));
      } else if (mobile.matches && !event.target.closest(".sidebar")) {
        closePanel(document.querySelector(".sidebar.open"));
      }
    },
    true,
  );

  // 대기 문구는 화면에서만 바꾼다. 서버를 반복해서 부르지 않는다.
  const waitingTexts = WAITING_TEXTS;
  let shownAt = null; // 대기 문구가 처음 보인 시각
  setInterval(() => {
    const waiting = document.querySelector("#chat .waiting");
    if (!waiting) {
      shownAt = null;
      return;
    }
    shownAt ??= Date.now();
    const turn = Math.floor((Date.now() - shownAt) / 2500);
    const text = waitingTexts[turn % waitingTexts.length];
    if (waiting.textContent !== text) waiting.textContent = text;
  }, 200);

  // 복사한 답변에는 화면용 링크와 물결표 표기 대신 원래 글자를 넣는다.
  const write = navigator.clipboard?.writeText.bind(navigator.clipboard);
  if (write) {
    navigator.clipboard.writeText = (text) =>
      write(
        text
          .replace(/\[(\[S\d+\])\]\(#source-S\d+\)/g, "$1")
          .replaceAll("&#126;", "~"),
      );
  }
}
