"use strict";

const theme = new URLSearchParams(location.search).get("v");
document.body.className = ["club", "compact"].includes(theme) ? theme : "read";
const main = document.querySelector("main");
const people = [
  ["Анастасия Константинова-Ветрова", "Пешком обхожу город вдоль трамвайных путей. Веду блокнот с маршрутами и собираю названия старых остановок."],
  ["Марк Тихонов", "Переплетаю книги и учусь печатать фотографии."],
  ["Нина Власова", "Вечером читаю в электричке, днём работаю в библиотеке."],
  ["Илья Серов", "Люблю долгие прогулки и короткие рассказы."]
];
const me = 3;
const clubs = [
  ["Городские прогулки", "Пиши, где начинается маршрут и сколько времени он занимает.\nПредупреждай о лестницах и закрытых проходах. Не публикуй коды от подъездов."],
  ["Книжная полка", "Укажи название и автора книги.\nПредупреди читателей, если раскрываешь финал."],
  ["Ночное небо", "Укажи время наблюдения и направление, в котором смотреть."]
];
const posts = [
  { by: 0, club: 0, time: "09:42",
    preview: "Куда исчезает трамвай за старой мельницей? Сегодня я наконец прошла весь путь вдоль рельсов до самой реки.",
    more: "За поворотом нашлась крошечная площадь. На ней до сих пор стоит синяя будка с расписанием, а вместо скамеек — три широких деревянных ступени. Отсюда хорошо видно, как поднимают мост.\n\nНа весь круг ушло сорок минут. Кто знает, можно ли со стороны пристани выйти прямо к саду?" },
  { by: 1, time: "09:18",
    preview: "Нашёл в ящике стола плёнку с прошлого лета. На всех тридцати шести кадрах один и тот же двор в разное время суток." },
  { by: 2, club: 1, time: "08:57",
    preview: "Что вы читаете в дороге? Ищу рассказы, которые можно дочитать за шесть остановок и ещё успеть посмотреть в окно." },
  { by: 0, time: "08:31",
    preview: "На обороте старой карты обнаружился чей-то список покупок. Молоко, гвозди, белая краска и два билета на паром." },
  { by: 1, club: 2, time: "07:46",
    preview: "Вчера у водонапорной башни выключили фонари. Впервые разглядел над городом Плеяды без бинокля." },
  { by: 2, club: 0, time: "07:20",
    preview: "От станции до оранжереи теперь есть пешеходная дорожка. Обратный путь через рощу занял двадцать минут." }
];
posts[0].comments = [
  { by: 1, time: "10:03", text: "У пристани есть зелёная калитка. За ней дорожка к саду, но в выходные её иногда закрывают." },
  { by: 0, time: "10:12", parent: 0, text: "Это та, что рядом с лодочной станцией?" },
  { by: 1, time: "10:15", parent: 1, text: "Да, сразу за киоском. Если будет закрыто, обойди вдоль канала." },
  { by: 2, time: "10:27", text: "В субботу прошла там с коляской. На дорожке есть две ступеньки." }
];
const member = new Set([0, 1]);
const drafts = new Map();

const paths = {
  write: "M5 19l1-5L17 3l4 4L10 18l-5 1ZM14 6l4 4M4 22h16",
  back: "M20 12H4m7-7-7 7 7 7",
  reply: "M10 5 3 12l7 7v-4c5 0 8 0 11 4 0-7-4-10-11-10Z",
  open: "M4 12h16m-7-7 7 7-7 7",
  person: "M3 20v-1a9 6 0 0 1 18 0v1M16 7a4 4 0 1 1-8 0 4 4 0 1 1 8 0",
  city: "M2 21h20M4 20V9h5m0 11V4l6-2v18m0-10h5v10M12 7v1m0 3v1m0 3v1",
  book: "M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14",
  star: "m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5Z"
};
function icon(name) {
  return `<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
}

function escapeText(value) {
  return value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
}

function badge(id) {
  return `<span class="badge b${id ?? "solo"}" aria-hidden="true">${icon(["city", "book", "star"][id] ?? "person")}</span>`;
}

function author(id) {
  return `<a class="author" href="#profile/${id}"><span class="avatar a${id}" aria-hidden="true">${people[id][0][0]}</span><span data-copy>${people[id][0]}</span></a>`;
}

function time(value) {
  return `<time datetime="2026-06-14T${value}:00+03:00"><span>14 июня 2026</span> ${value}</time>`;
}

function source(id) {
  return id === undefined ? `<span class="solo">${badge()}Пост без сообщества</span>` :
    `<a class="community" href="#community/${id}">${badge(id)}<span data-copy>${clubs[id][0]}</span></a>`;
}

function write(id) {
  return `<a class="primary" href="#write${id === undefined ? "" : "/" + id}">${icon("write")}Написать пост</a>`;
}

function back() {
  const prior = history.state?.from;
  const labels = { feed: "К ленте", profile: "К профилю", community: "К сообществу", post: "К посту", account: "К аккаунту" };
  return `<a href="#feed" class="back">${icon("back")}${labels[prior] ?? "К ленте"}</a>`;
}

function entries(filter) {
  const order = posts.map((_, index) => index).sort((a, b) => posts[b].time.localeCompare(posts[a].time) || b - a);
  return `<ol class="entries">${order.map(index => {
    const post = posts[index];
    if (!filter(post)) return "";
    return `<li id="entry-${index}">
      <article>
        <div class="meta">${theme === "club" ? source(post.club) + author(post.by) : author(post.by) + source(post.club)}${time(post.time)}</div>
        <a class="preview" id="open-${index}" href="#post/${index}">
          <span dir="auto" data-copy>${escapeText(post.preview)}</span>
          <span class="more">Открыть пост ${icon("open")}</span>
        </a>
      </article>
    </li>`;
  }).join("")}</ol>`;
}

function feed() {
  return `<div class="title"><h1>Свежее</h1>${write()}</div>${entries(() => true)}<p class="end">Конец ленты</p>`;
}

function profile(id) {
  const [name, bio] = people[id];
  return `${back()}<div class="split">
    <section class="identity"><span class="portrait a${id}" aria-hidden="true">${name[0]}</span>
    <h1 data-copy>${name}</h1><p data-copy>${bio}</p>${id === me ? write() : ""}</section>
    <section><h2>Посты автора</h2>${posts.some(p => p.by === id) ? entries(p => p.by === id) : "Здесь пока нет постов."}</section>
  </div>`;
}

function community(id) {
  return `${back()}<div class="split">
    <section class="identity">${badge(id)}<h1 data-copy>${clubs[id][0]}</h1>
      <p role="status">${member.has(id) ? "Ты участвуешь в сообществе и можешь здесь писать." : "Вступи, чтобы писать в этом сообществе."}</p>
      <div class="actions">${member.has(id) ? write(id) : ""}
      <button id="membership" class="${member.has(id) ? "secondary" : "primary"}">${member.has(id) ? "Выйти из сообщества" : "Вступить в сообщество"}</button></div>
    </section>
    <section><h2>Правила сообщества</h2><p class="prose" data-copy>${clubs[id][1]}</p></section>
  </div>`;
}

function account() {
  return `${back()}<h1>Мой аккаунт</h1><p>${author(me)}</p>${write()}`;
}

function postPage(id) {
  const post = posts[id];
  const comments = post.comments ?? [];
  return `${back()}<article class="story">
    <h1>${source(post.club)}</h1>
    <div class="byline">${author(post.by)}${time(post.time)}</div>
    <p class="prose" dir="auto" data-copy>${escapeText(post.preview + (post.more ? "\n\n" + post.more : ""))}</p>
  </article>
  <section class="discussion">
    <h2>Обсуждение <span>${comments.length}</span></h2>
    <div id="top-form"></div><div id="comments"></div>
  </section>`;
}

function discussion(error) {
  const comments = posts[id].comments ??= [];
  const draft = drafts.get(id) ?? { text: "" };
  drafts.set(id, draft);
  const thread = document.querySelector("#comments");
  function branch(parent, depth) {
    return comments.map((comment, index) => {
      if (comment.parent !== parent) return "";
      const parentLink = parent === undefined ? "" :
        `<a class="parent" href="#comment-${parent}">${icon("reply")}В ответ на комментарий · ${people[comments[parent].by][0]}</a>`;
      return `<article id="comment-${index}" tabindex="-1" style="--level:${Math.min(depth, 3)}">
        <div class="byline">${author(comment.by)}${time(comment.time)}</div>
        ${parentLink}<p dir="auto" data-copy>${escapeText(comment.text)}</p>
        <button class="reply" id="reply-${index}" data-index="${index}">${icon("reply")}Ответить</button>
      </article>${branch(index, depth + 1)}`;
    }).join("");
  }
  thread.innerHTML = comments.length ? branch(undefined, 0) : "<p>Пока нет комментариев.</p>";
  const form = document.createElement("form");
  form.noValidate = true;
  form.innerHTML = `<label for="comment"></label>
    <textarea id="comment" rows="2" maxlength="2000" aria-describedby="problem" dir="auto"></textarea>
    <p id="notice" role="status" hidden></p>
    <p id="problem" role="alert" hidden>Введи текст перед отправкой.</p>
    <div class="actions"><button id="send" class="primary">Отправить</button>
      <button type="button" class="secondary" id="cancel">Отменить ответ</button></div>`;
  const field = form.querySelector("textarea");
  field.value = draft.text;
  const problem = form.querySelector("#problem");

  function select(index, focus) {
    draft.parent = index;
    const root = index === undefined;
    form.querySelector("label").textContent = root ? "Твой комментарий" : "Твой ответ · " + people[comments[index].by][0];
    form.querySelector("#cancel").hidden = root;
    form.querySelector("#send").textContent = root ? "Отправить" : "Отправить ответ";
    if (root) document.querySelector("#top-form").append(form);
    else document.querySelector("#comment-" + index).after(form);
    problem.hidden = true;
    field.removeAttribute("aria-invalid");
    const notice = form.querySelector("#notice");
    notice.hidden = !focus || !field.value.trim();
    notice.textContent = root ? "Текст сохранён. Теперь он появится под постом." : "Текст сохранён. Перед отправкой проверь адресата.";
    if (focus) field.focus();
  }

  thread.onclick = event => {
    const reply = event.target.closest(".reply");
    if (reply) select(Number(reply.dataset.index), true);
  };
  form.querySelector("#cancel").onclick = () => select(undefined, true);
  field.oninput = () => {
    draft.text = field.value;
    problem.hidden = true;
    field.removeAttribute("aria-invalid");
  };
  form.onsubmit = event => {
    event.preventDefault();
    if (!field.value.trim()) {
      problem.hidden = false;
      field.setAttribute("aria-invalid", "true");
      if (error && embedded) {
        field.classList.add("example-focus");
        field.onfocus = () => field.classList.remove("example-focus");
        scrollTo(0, field.getBoundingClientRect().top + scrollY - (innerHeight - field.offsetHeight) / 2);
        return;
      }
      field.focus();
      field.scrollIntoView({ block: "center" });
      return;
    }
    const index = comments.length;
    comments.push({ by: me, parent: draft.parent, text: field.value, time: "10:40" });
    drafts.delete(id);
    render();
    document.querySelector("#comment-" + index).focus();
  };
  select(error ? 1 : draft.parent, false);
  if (error) {
    history.replaceState(history.state, "", "#post/0");
    form.requestSubmit();
    error = false;
  }
}

function composer() {
  const choices = [...member].map(key => `<option value="${key}">${clubs[key][0]}</option>`).join("");
  return `${back()}<h1>Написать пост</h1>
    <form id="compose">
      <label for="place">Где опубликовать</label>
      <select id="place" required>
        <option value="">Выбери место</option><option value="solo">Без сообщества</option>${choices}
      </select>
      <label for="text">Текст поста</label>
      <textarea id="text" dir="auto" rows="6" required maxlength="10000"></textarea>
      <p>Пост появится только в этом примере.</p>
      <button class="primary" id="publish">Опубликовать</button>
    </form>`;
}

function bindComposer(raw) {
  const form = document.querySelector("#compose");
  const place = form.querySelector("select");
  if (member.has(Number(raw))) place.value = raw;
  const field = form.querySelector("textarea");
  field.oninput = () => field.setCustomValidity(field.value.trim() ? "" : "Введи текст поста.");
  form.onsubmit = event => {
    event.preventDefault();
    const index = posts.length;
    posts.push({ by: me, club: place.value === "solo" ? undefined : Number(place.value),
      preview: field.value, time: "10:40" });
    history.replaceState(history.state, "", "#post/" + index);
    render();
    scrollTo(0, 0);
  };
}

const pages = { feed, profile, community, account, post: postPage, write: composer };
let page;
let id;

function render() {
  const [route, raw] = location.hash.slice(1).split("/");
  page = route === "error" ? "post" : Object.hasOwn(pages, route) ? route : "feed";
  const list = { profile: people, community: clubs, post: posts }[page];
  id = list?.[Number(raw)] ? Number(raw) : 0;
  main.dataset.page = page;
  main.innerHTML = pages[page](id);
  if (page === "post") discussion(route === "error");
  if (page === "write") bindComposer(raw);
  if (page === "community") {
    document.querySelector("#membership").onclick = () => {
      if (member.has(id)) member.delete(id);
      else member.add(id);
      render();
      document.querySelector("#membership").focus();
    };
  }
  document.querySelector("#account").hidden = page === "profile" || page === "account";
  document.title = main.querySelector("h1").textContent + " — ImageBoard";
  document.querySelectorAll("nav a").forEach(link => {
    if (link.hash === "#" + page) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

// В галерее общая история браузера у всех трёх рамок. Возврат по ссылке
// внутри одной рамки не должен переключать соседний пример.
const embedded = window.top !== window;
const trail = [];
history.scrollRestoration = "manual";

function restore(state) {
  render();
  scrollTo(0, state?.y ?? 0);
  document.links[state?.link]?.focus({ preventScroll: true });
}

document.addEventListener("click", event => {
  const link = event.target.closest("a");
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button) return;
  event.preventDefault();
  if (link.classList.contains("parent")) {
    document.querySelector(link.hash).focus();
    return;
  }
  if (link.classList.contains("back") && history.state?.from) {
    if (!embedded) return history.back();
    const previous = trail.pop();
    if (previous) {
      history.replaceState(previous.state, "", previous.url);
      restore(previous.state);
      return;
    }
  }

  const state = { ...history.state, y: scrollY, link: Array.from(document.links).indexOf(link) };
  history.replaceState(state, "");
  if (embedded) {
    trail.push({ url: location.href, state });
    history.replaceState({ from: page }, "", link.hash);
  } else {
    history.pushState({ from: page }, "", link.hash);
  }
  render();
  scrollTo(0, 0);
  (main.querySelector(".back") ?? document.querySelector("#fresh")).focus({ preventScroll: true });
});
window.addEventListener("popstate", event => restore(event.state));
render();
