/* 内容归档：把你自己的收藏整理成一份链接清单。

   在已经登录、已经打开收藏页的浏览器里运行。它只滚动这个页面、收集作品链接，
   不发送任何数据，不读取登录信息，也不改动你的收藏。

   运行后看 window.__contentArchive：
     status  running / done / stopped / error
     count   已收集的条数          expected  页面上写的总数（有的页面不写）
     text()  链接清单              stop()    提前结束        download()  保存成文件
   选项放在 window.__contentArchiveOptions：{download: false, minutes: 60, anyPage: false} */
(() => {
  "use strict";
  const options = {download: true, minutes: 60, anyPage: false, settle: 1500, ...window.__contentArchiveOptions};

  const SITES = {
    douyin: {
      name: "抖音收藏", host: /(^|\.)douyin\.com$/, pause: 900,
      page: "https://www.douyin.com/user/self?showTab=favorite_collection",
      here: () => /^\/user\//.test(location.pathname) && /favorite/.test(location.search),
      find: () => document.querySelectorAll('a[href*="/video/"],a[href*="/note/"]'),
      read(url) {
        const found = /\/(video|note)\/(\d{6,24})(?:\/|$)/.exec(url.pathname);
        return found && {id: found[2], link: `https://www.douyin.com/${found[1]}/${found[2]}`};
      },
    },
    xiaohongshu: {
      name: "小红书收藏", host: /(^|\.)(xiaohongshu|rednote)\.com$/, pause: 1600,  // quick scrolling brings up a security check
      page: "https://www.xiaohongshu.com/ （点右下角“我”，再点“收藏”）",
      here: () => /^\/user\/profile\//.test(location.pathname) && /tab=fav/.test(location.search),
      find: () => document.querySelectorAll('a[href*="/explore/"],a[href*="/user/profile/"],a[href*="/discovery/item/"]'),
      read(url) {
        const found = /\/(?:explore|discovery\/item|user\/profile\/[0-9a-f]{24})\/([0-9a-f]{24})(?:\/|$)/i.exec(url.pathname);
        if (!found) return null;
        const kept = new URLSearchParams();
        for (const name of ["xsec_token", "xsec_source"]) if (url.searchParams.get(name)) kept.set(name, url.searchParams.get(name));
        return {id: found[1].toLowerCase(), link: `https://www.xiaohongshu.com/explore/${found[1].toLowerCase()}${kept.size === 0 ? "" : "?" + kept}`,
          weak: !kept.get("xsec_token")};
      },
      expected: () => [...document.querySelectorAll("div,span")].filter((e) => !e.children.length && shown(e))
        .map((e) => /^笔记\s*[・·]\s*(\d+)$/.exec(e.textContent.trim())).find(Boolean)?.[1],
    },
    x: {
      name: "X 书签", host: /(^|\.)(x|twitter)\.com$/, pause: 900,
      page: "https://x.com/i/bookmarks",
      here: () => /^\/i\/bookmarks/.test(location.pathname),
      // The first link of a post that leads to a post is its own time stamp. Photos and quoted posts come later.
      find: () => [...document.querySelectorAll("article")].filter((a) => !a.parentElement.closest("article"))
        .map((a) => [...a.querySelectorAll('a[href*="/status/"]')].find((l) => /\/status\/\d+\/?$/.test(l.pathname))).filter(Boolean),
      read(url) {
        const found = /^\/([A-Za-z0-9_]{1,15})\/status\/(\d{1,20})/.exec(url.pathname);
        return found && {id: found[2], link: `https://x.com/${found[1]}/status/${found[2]}`};
      },
    },
  };

  // Lists of other tabs stay in the page, either without size or pushed out sideways. Footers link to works of strangers.
  function shown(element) {
    const box = element.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && box.right > 0 && box.left < innerWidth && !element.closest("footer,header,nav,aside");
  }

  function scroller(start) {
    for (let e = start; e && e !== document.body; e = e.parentElement) {
      if (e.scrollHeight > e.clientHeight + 40 && /auto|scroll|overlay/.test(getComputedStyle(e).overflowY)) return e;
    }
    return document.scrollingElement || document.documentElement;
  }

  if (window.__contentArchive?.status === "running") return "已经在收集了，看 window.__contentArchive.count";

  const site = Object.values(SITES).find((one) => one.host.test(location.hostname) || one.name === options.site);
  const found = new Map();
  const state = window.__contentArchive = {
    status: "running", collection: site?.name, message: "", expected: null,
    get count() { return found.size; },
    get links() { return [...found.values()].map((one) => one.link); },
    text() {
      return [`# collection: ${site.name}`, `# exported: ${new Date().toISOString()}, ${found.size} links, ${state.status}`, ...state.links, ""].join("\n");
    },
    stop() { if (state.status === "running") state.status = "stopped"; },
    download() {
      const link = document.createElement("a");
      link.href = URL.createObjectURL(new Blob([state.text()], {type: "text/plain"}));
      link.download = `${site.name.replace(/\s/g, "")}-${new Date().toLocaleDateString("sv")}.txt`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    },
  };

  function fail(message) {
    state.status = "error";
    state.message = message;
    console.warn("[内容归档] " + message);
    return message;
  }
  if (!site) return fail("这里不是抖音、小红书或 X 的页面。");
  if (!options.anyPage && !site.here()) return fail(`请先打开你的${site.name}页再运行：${site.page}`);

  function collect() {
    let first = null;
    for (const anchor of site.find()) {
      if (!shown(anchor)) continue;
      const one = site.read(new URL(anchor.getAttribute("href"), location.href));
      if (!one) continue;
      first = first || anchor;
      if (!found.has(one.id) || (found.get(one.id).weak && !one.weak)) found.set(one.id, one);
    }
    state.expected = Number(site.expected?.()) || state.expected;
    return first;
  }

  const badge = document.createElement("button");
  badge.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483647;padding:10px 14px;border:0;border-radius:8px;background:#111;color:#fff;font:14px/1.4 sans-serif;cursor:pointer";
  badge.onclick = () => (state.status === "running" ? state.stop() : badge.remove());
  const show = (text) => { badge.textContent = text; };

  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  // The tab next to the favourites often has the same path, so the page is judged as a whole.
  const start = location.pathname;
  const away = () => location.pathname !== start || (!options.anyPage && !site.here());

  // A list that could not load says so in a short line of its own, outside of the posts.
  const trouble = () => [...document.querySelectorAll("div,span,p,button")].some((e) => !e.children.length && e.textContent.length < 60
    && /出错了|加载失败|点击重试|Something went wrong|Try reloading/i.test(e.textContent) && shown(e) && !e.closest("article,section,li,a"));

  // A slow next page looks like the end of the list. Only after about half a minute without anything new is it one.
  const PATIENCE = 8;
  async function run() {
    const end = Date.now() + options.minutes * 60000;
    let why = "";
    document.body.append(badge);
    let list = scroller(collect());
    list.scrollTop = 0;
    await wait(options.settle);
    for (let quiet = 0; state.status === "running" && quiet < PATIENCE;) {
      if (away()) {  // links of another page or tab are none of the user's favourites
        state.stop();
        why = "页面被切走了，";
        break;
      }
      const before = found.size, height = list.scrollHeight;
      const first = collect();
      if (first && !list.contains(first)) list = scroller(first);
      show(`内容归档：已收集 ${found.size} 条，点这里停止`);
      const bottom = list.scrollTop + list.clientHeight >= list.scrollHeight - 5;
      if (bottom && quiet) list.scrollTop -= Math.min(300, list.clientHeight / 2);  // some lists only load on a new arrival at the end
      await wait(bottom ? options.settle * (1 + quiet / 2) : options.pause || site.pause);
      list.scrollTop += Math.max(200, list.clientHeight * 0.7);
      await wait(bottom ? options.settle / 3 : 0);
      if (!away()) collect();
      quiet = bottom && found.size === before && list.scrollHeight === height ? quiet + 1 : 0;
      if (Date.now() > end) {
        state.stop();
        why = `到了 ${options.minutes} 分钟的上限，`;
      }
    }
    if (state.status === "running" && trouble()) {
      state.status = "stopped";
      why = "页面显示加载出错，刷新后再运行一次，";
    }
    if (state.status === "running") state.status = "done";
    const all = state.expected && state.expected !== found.size ? `，页面上写的是 ${state.expected} 条` : "";
    state.message = found.size ? `${state.status === "done" ? "已滚到底" : why + "清单不完整"}，共 ${found.size} 条${all}` : "没有找到作品，请确认已经登录、收藏已经显示出来";
    show(`内容归档：${state.message}`);
    console.info("[内容归档] " + state.message);
    if (options.download && found.size) state.download();
  }
  run().catch((error) => fail(`页面结构和预期不一样：${error.message}`));
  return `开始收集${site.name}，进度看 window.__contentArchive.count`;
})();
