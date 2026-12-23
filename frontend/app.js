import Keycloak from "/keycloak.js?v=2";

const keycloak = new Keycloak({
  url: `${location.origin}/auth`,
  realm: "epl",
  clientId: "epl-web"
});

try {
  await keycloak.init({
    onLoad: "login-required",
    pkceMethod: "S256",
    checkLoginIframe: false,
    redirectUri: `${location.origin}/`
  });
} catch (error) {
  document.querySelector("#auth-user").textContent = "Ошибка авторизации";
  throw error;
}

const roles = keycloak.realmAccess?.roles || [];
const isAdmin = roles.includes("admin");
const canWrite = isAdmin || roles.includes("analyst");

if (!canWrite && !roles.includes("viewer")) {
  document.querySelector("#auth-user").textContent = "Нет прав доступа";
  throw new Error("Access denied");
}

const canEdit = (record) =>
  isAdmin || (canWrite && record.owner_id === keycloak.subject);

document.querySelector("#auth-user").textContent =
  `${keycloak.tokenParsed.preferred_username} · ${isAdmin ? "Admin" : canWrite ? "Analyst" : "Viewer"}`;

document.querySelector("#auth-admin").hidden = !isAdmin;
document.querySelector("#auth-logout").hidden = false;
document.querySelector("#auth-logout").addEventListener("click", () =>
  keycloak.logout({ redirectUri: `${location.origin}/` })
);

document.querySelector("main").hidden = false;

const form = document.querySelector("#analytics-form");
const results = document.querySelector("#results");
const message = document.querySelector("#message");
const submitButton = form.querySelector("button");
const analyzeLabel = document.querySelector("#analyze-label");
const serviceStatus = document.querySelector("#service-status");
const saveAnalysisButton = document.querySelector("#save-analysis");
saveAnalysisButton.hidden = !canWrite;
const libraryMessage = document.querySelector("#library-message");
const savedList = document.querySelector("#saved-analyses");
const editor = document.querySelector("#saved-analysis-dialog");
const editorForm = document.querySelector("#saved-analysis-form");
const editorMessage = document.querySelector("#editor-message");
const editorSave = document.querySelector("#editor-save");
const teamInput = document.querySelector("#team");
const teamsStatus = document.querySelector("#teams-status");
let teamNames = null;
let currentAnalysis = null;
let editorRecord = null;
let editorParameters = null;
let libraryOffset = 0;
let libraryRequest = 0;
const pageSize = 20;

const setText = (id, value) => {
  document.querySelector(`#${id}`).textContent = value ?? "—";
};
const wait = (milliseconds) => new Promise((resolve) => setTimeout(resolve, milliseconds));
const errorText = (error) => error.message === "Failed to fetch"
  ? "Сервис недоступен. Повторите попытку позже."
  : error.message === "No matches found for this team and season"
    ? "У этой команды нет матчей в выбранном сезоне."
    : error.message;

async function readJson(response) {
  if (response.status === 204) return null;
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    throw new Error(Array.isArray(detail)
      ? detail.map((item) => `${item.loc.at(-1)}: ${item.msg}`).join("; ")
      : detail || `Ошибка запроса (HTTP ${response.status})`);
  }
  return body;
}

async function request(path, method = "GET", data) {
  try {
    await keycloak.updateToken(30);
  } catch {
    await keycloak.login({ redirectUri: `${location.origin}/` });
    throw new Error("Сессия истекла");
  }

  return readJson(await fetch(`/api${path}`, {
    method,
    cache: "no-store",
    headers: {
      "Authorization": `Bearer ${keycloak.token}`,
      ...(data === undefined ? {} : {
        "Content-Type": "application/json"
      })
    },
    ...(data === undefined ? {} : {
      body: JSON.stringify(data)
    })
  }));
}

async function waitForJob(jobId) {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    const job = await request(`/analytics/jobs/${jobId}`);
    if (job.status === "done") return job.result;
    if (job.status === "failed") throw new Error(job.error || "Расчёт завершился с ошибкой");
    message.textContent = job.status === "running"
      ? "Обрабатываем данные…"
      : "Задание ожидает обработки…";
    await wait(1_000);
  }
  throw new Error("Расчёт занимает слишком много времени. Проверьте результат позже.");
}

async function runAnalysis(parameters) {
  if (submitButton.disabled) return;
  message.textContent = "";
  currentAnalysis = null;
  results.hidden = true;
  saveAnalysisButton.disabled = true;
  submitButton.disabled = true;
  analyzeLabel.textContent = "Загружаем…";
  try {
    const job = await request("/analytics/jobs", "POST", parameters);
    message.textContent = "Задание принято…";
    const body = await waitForJob(job.job_id);
    for (const category of ["rain", "dry"]) {
      setText(`${category}-matches`, body[category].matches);
      setText(`${category}-goals`, body[category].avg_goals);
      setText(`${category}-xg`, body[category].avg_xg);
    }
    setText("result-meta", `${body.team} · ${body.season} · ${body.matches_total} матчей`);
    currentAnalysis = { team: body.team, season: body.season };
    message.textContent = "";
    results.hidden = false;
    saveAnalysisButton.disabled = !canWrite;
    results.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    message.textContent = errorText(error);
  } finally {
    submitButton.disabled = false;
    analyzeLabel.textContent = "Провести анализ";
  }
}

// Keep the directory optional: analysis still works if Match Service is temporarily unavailable.
async function loadTeams() {
  try {
    const names = await request("/teams");
    if (!Array.isArray(names) || !names.every((name) => typeof name === "string")) {
      throw new Error("Некорректный список команд");
    }
    teamNames = names;
    document.querySelector("#teams").replaceChildren(...names.map((name) => {
      const option = document.createElement("option");
      option.value = name;
      return option;
    }));
    teamsStatus.textContent = "Начните вводить название или выберите команду из списка.";
  } catch {
    teamsStatus.textContent = "Подсказки временно недоступны. Можно ввести название команды вручную.";
  }
}
loadTeams();

function canonicalTeam(value) {
  const normalized = value.trim().toLocaleLowerCase("en-US");
  return teamNames?.find((name) => name.toLocaleLowerCase("en-US") === normalized);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const data = new FormData(form);
  const inputTeam = data.get("team").trim();
  const canonical = canonicalTeam(inputTeam);
  if (teamNames !== null && !canonical) {
    message.textContent = "Команда не найдена. Выберите название из списка.";
    teamInput.focus();
    return;
  }
  teamInput.value = canonical || inputTeam;
  runAnalysis({ team: teamInput.value, season: data.get("season") });
});

fetch("/api/health").then((response) => {
  if (!response.ok) throw new Error();
  serviceStatus.lastChild.textContent = " Analytics online";
}).catch(() => {
  serviceStatus.lastChild.textContent = " Analytics offline";
  serviceStatus.classList.add("offline");
});

function openEditor(record = null) {
  if (!canWrite || (record && !canEdit(record))) return;
  if (!record && !currentAnalysis) return;
  editorRecord = record;
  editorParameters = record
    ? { team: record.team, season: record.season }
    : { ...currentAnalysis };
  setText("editor-title", record ? "Изменить сохранённый анализ" : "Сохранить анализ");
  setText("editor-parameters", `${editorParameters.team} · ${editorParameters.season}`);
  editorForm.elements.title.value = record?.title
    ?? `${editorParameters.team} · ${editorParameters.season}`;
  editorForm.elements.note.value = record?.note ?? "";
  editorMessage.textContent = "";
  editor.showModal();
  editorForm.elements.title.focus();
}

saveAnalysisButton.addEventListener("click", () => openEditor());
document.querySelector("#editor-cancel").addEventListener("click", () => editor.close());

editorForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (editorSave.disabled) return;
  const title = editorForm.elements.title.value.trim();
  if (!title) {
    editorMessage.textContent = "Укажите название анализа.";
    return;
  }
  editorSave.disabled = true;
  document.querySelector("#editor-cancel").disabled = true;
  editorMessage.textContent = "Сохраняем…";
  try {
    const fields = { title, note: editorForm.elements.note.value };
    if (editorRecord) {
      await request(`/saved-analyses/${editorRecord.id}`, "PATCH", fields);
    } else {
      await request("/saved-analyses", "POST", { ...editorParameters, ...fields });
      libraryOffset = 0;
    }
    editor.close();
    await loadLibrary();
  } catch (error) {
    editorMessage.textContent = errorText(error);
  } finally {
    editorSave.disabled = false;
    document.querySelector("#editor-cancel").disabled = false;
  }
});

// All user-provided strings are inserted as text, never HTML.
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function savedCard(record) {
  const card = element("li", undefined, "saved-card");
  card.append(
    element("h3", record.title),
    element("p", `${record.team} · ${record.season}`, "saved-parameters"),
  );
  if (record.note) card.append(element("p", record.note, "saved-note"));
  card.append(element("p", `Сохранено ${new Date(record.created_at).toLocaleString("ru-RU")}`, "saved-date"));
  const actions = element("div", undefined, "saved-actions");
  const open = element("button", "Открыть анализ");
  const edit = element("button", "Изменить", "secondary");
  const remove = element("button", "Удалить", "secondary delete");
  for (const button of [open, edit, remove]) button.type = "button";
  open.addEventListener("click", () => {
    if (submitButton.disabled) {
      libraryMessage.textContent = "Дождитесь завершения текущего анализа.";
      return;
    }
    form.elements.team.value = record.team;
    if (![...form.elements.season.options].some((option) => option.value === record.season)) {
      form.elements.season.add(new Option(record.season, record.season));
    }
    form.elements.season.value = record.season;
    runAnalysis({ team: record.team, season: record.season });
  });
  edit.addEventListener("click", () => openEditor(record));
  remove.addEventListener("click", async () => {
    if (!window.confirm(`Удалить «${record.title}» из библиотеки?`)) return;
    remove.disabled = true;
    try {
      await request(`/saved-analyses/${record.id}`, "DELETE");
      await loadLibrary();
    } catch (error) {
      libraryMessage.textContent = errorText(error);
      remove.disabled = false;
    }
  });
  actions.append(open);
  if (canEdit(record)) actions.append(edit, remove);
  card.append(actions);
  return card;
}

async function loadLibrary() {
  const version = ++libraryRequest;
  libraryMessage.textContent = "Загружаем библиотеку…";
  try {
    const records = await request(`/saved-analyses?limit=${pageSize + 1}&offset=${libraryOffset}`);
    if (version !== libraryRequest) return;
    if (records.length === 0 && libraryOffset > 0) {
      libraryOffset = Math.max(0, libraryOffset - pageSize);
      return loadLibrary();
    }
    savedList.replaceChildren(...records.slice(0, pageSize).map(savedCard));
    libraryMessage.textContent = records.length ? "" : "Пока нет сохранённых анализов. Выполните анализ и сохраните его.";
    document.querySelector("#library-pagination").hidden = libraryOffset === 0 && records.length <= pageSize;
    document.querySelector("#library-previous").disabled = libraryOffset === 0;
    document.querySelector("#library-next").disabled = records.length <= pageSize;
    setText("library-page", `Страница ${Math.floor(libraryOffset / pageSize) + 1}`);
  } catch (error) {
    if (version === libraryRequest) libraryMessage.textContent = errorText(error);
  }
}

document.querySelector("#refresh-library").addEventListener("click", () => loadLibrary());
document.querySelector("#library-previous").addEventListener("click", () => {
  libraryOffset = Math.max(0, libraryOffset - pageSize);
  loadLibrary();
});
document.querySelector("#library-next").addEventListener("click", () => {
  libraryOffset += pageSize;
  loadLibrary();
});
loadLibrary();
