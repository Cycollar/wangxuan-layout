import { createHash } from "node:crypto";
import { readFile, realpath, stat } from "node:fs/promises";
import { parseArgs } from "node:util";

const LIBRARY_INPUTS = new Map([
  ["personal", "#imageFileUploadInput"],
  ["team", "#teamImageFileUploadInput"],
]);

class ConnectionError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

async function findTarget(port, draft, targetId, timeout) {
  let targets;
  try {
    const response = await fetch(`http://127.0.0.1:${port}/json/list`, {
      signal: AbortSignal.timeout(timeout),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    targets = await response.json();
    if (!Array.isArray(targets)) throw new Error("无效的目标列表");
  } catch (error) {
    throw new ConnectionError("CDP_UNAVAILABLE",
      `无法读取 127.0.0.1:${port} 的调试目标，请检查 Edge 是否以调试端口启动（${error.message}）`);
  }

  const matches = targets.filter((target) => {
    const url = URL.parse(target.url);
    return target.type === "page" && url?.origin === "https://xiumi.us" &&
      /^\/studio\/v5\/?$/.test(url.pathname) && url.hash === draft &&
      (!targetId || targetId === target.id);
  });
  if (!matches.length) {
    throw new ConnectionError("DRAFT_NOT_FOUND", "调试浏览器中没有匹配的秀米草稿标签页");
  }
  if (matches.length > 1) {
    throw new ConnectionError("AMBIGUOUS_DRAFT",
      `同一草稿存在多个标签页，请确认后用 --target 指定：${matches.map(({ id }) => id).join(", ")}`);
  }
  const endpoint = URL.parse(matches[0].webSocketDebuggerUrl);
  if (endpoint?.protocol !== "ws:" || !["127.0.0.1", "localhost", "[::1]"].includes(endpoint.hostname) ||
      !endpoint.pathname.startsWith("/devtools/page/") || Number(endpoint.port) !== port) {
    throw new ConnectionError("CDP_ENDPOINT_INVALID", "未返回同一调试端口上的本机页面连接地址");
  }
  return { endpoint, id: matches[0].id };
}

function waitForSocket(socket, event, timeout, send) {
  return new Promise((resolve, reject) => {
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    function finish(callback, value) {
      clearTimeout(timer);
      listeners.abort();
      callback(value);
    }
    const disconnected = () => finish(reject, new ConnectionError("CDP_DISCONNECTED", "调试连接已断开"));
    const timer = setTimeout(() => finish(reject,
      new ConnectionError("CDP_TIMEOUT", "调试命令超时，请先核对页面状态再决定是否重试")), timeout);
    socket.addEventListener("error", disconnected, options);
    socket.addEventListener("close", disconnected, options);
    socket.addEventListener(event, (message) => {
      if (event === "open") return finish(resolve);
      try {
        const response = JSON.parse(message.data);
        if (response.id === send.id) finish(resolve, response);
      } catch (error) {
        finish(reject, error);
      }
    }, options);
    if (send) {
      try {
        socket.send(JSON.stringify(send));
      } catch (error) {
        finish(reject, error);
      }
    }
  });
}

async function withPage(endpoint, timeout, operation) {
  const socket = new WebSocket(endpoint);
  let id = 0;
  try {
    await waitForSocket(socket, "open", timeout);
    return await operation(async (method, params) => {
      const response = await waitForSocket(socket, "message", timeout, { id: ++id, method, params });
      if (response.error) throw new ConnectionError("CDP_COMMAND_FAILED", `${method}: ${response.error.message}`);
      return response.result;
    });
  } finally {
    socket.close();
  }
}

function guardDraft(draft) {
  return `if (location.origin !== "https://xiumi.us" ||
    !["/studio/v5", "/studio/v5/"].includes(location.pathname) ||
    location.hash !== ${JSON.stringify(draft)}) {
    throw Object.assign(new Error("页面已离开指定草稿"), { code: "WRONG_DRAFT" });
  }`;
}

async function evaluate(send, draft, body) {
  const { result, exceptionDetails } = await send("Runtime.evaluate", {
    expression: `(async () => {
      try {
        ${guardDraft(draft)}
        const value = await (async () => {\n${body}\n})();
        return { ok: true, value };
      } catch (error) {
        return { ok: false, code: error?.code, message: error?.message ?? String(error) };
      }
    })()`,
    awaitPromise: true,
    returnByValue: true,
  });
  if (exceptionDetails || !result?.value) {
    throw new ConnectionError("PAGE_SCRIPT_FAILED", exceptionDetails?.exception?.description ??
      exceptionDetails?.text ?? "页面脚本未返回结果");
  }
  const response = result.value;
  if (!response.ok) throw new ConnectionError(response.code ?? "PAGE_SCRIPT_FAILED", response.message);
  return response.value ?? null;
}

async function loadBatch() {
  const source = await readFile(new URL("xiumi_batch.js", import.meta.url), "utf8");
  const version = JSON.stringify(createHash("sha256").update(source).digest("hex"));
  return `if (globalThis.__xiumiCdpBatchVersion !== ${version} || !globalThis.XiumiBatch) {
    ${source}
    globalThis.__xiumiCdpBatchVersion = ${version};
  }`;
}

async function localFiles(paths) {
  const files = [];
  for (const path of paths) {
    const file = await realpath(path);
    if (!(await stat(file)).isFile()) {
      throw new ConnectionError("INVALID_FILE", `请选择图片文件：${file}`);
    }
    files.push(file);
  }
  if (new Set(files).size !== files.length) {
    throw new ConnectionError("DUPLICATE_FILE", "同一批次包含重复的本地路径");
  }
  return files;
}

async function upload(send, draft, library, files) {
  const selector = LIBRARY_INPUTS.get(library);
  const { result, exceptionDetails } = await send("Runtime.evaluate", {
    expression: `(() => {
      ${guardDraft(draft)}
      const inputs = document.querySelectorAll(${JSON.stringify(selector)});
      const input = inputs[0];
      if (inputs.length !== 1 || !(input instanceof HTMLInputElement) ||
          input.type !== "file" || input.matches(":disabled") ||
          (${files.length} > 1 && !input.multiple)) {
        throw new Error("目标图库的文件控件不可用，请打开指定图库并核对控件");
      }
      return input;
    })()`,
  });
  if (exceptionDetails || !result?.objectId) {
    throw new ConnectionError("FILE_INPUT_UNAVAILABLE",
      exceptionDetails?.exception?.description ?? "未找到可用的图库文件控件");
  }
  await send("DOM.setFileInputFiles", { files, objectId: result.objectId });
  return { selected: files.length, library };
}

async function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: {
      draft: { type: "string" }, port: { type: "string", default: "9222" },
      timeout: { type: "string", default: "15000" }, target: { type: "string" },
      script: { type: "string" }, library: { type: "string" }, help: { type: "boolean" },
    },
  });
  if (values.help) {
    process.stdout.write(
      "node xiumi_cdp.mjs probe|run|upload --draft '#/paper/for/…/cube/…' [--port 9222] [--target ID] [--timeout 15000]\n" +
      "run --script 任务脚本.js\nupload --library personal|team -- 图片文件…\n");
    return;
  }
  const [command, ...paths] = positionals;
  const port = Number(values.port);
  const timeout = Number(values.timeout);
  if (!["probe", "run", "upload"].includes(command) ||
      !/^#\/paper\/for\/[^/]+\/cube\/[^/]+\/?$/.test(values.draft ?? "") ||
      !Number.isInteger(port) || port < 1 || port > 65535 ||
      !Number.isInteger(timeout) || timeout < 1 || timeout > 120000 ||
      (command === "run") !== Boolean(values.script) ||
      (command === "upload" ? !LIBRARY_INPUTS.has(values.library) || !paths.length :
        values.library !== undefined || paths.length)) {
    throw new ConnectionError("INVALID_ARGUMENTS", "命令参数有误，请运行 --help");
  }
  if (typeof WebSocket !== "function") {
    throw new ConnectionError("NODE_UNSUPPORTED", "需要启用全局 WebSocket 的 Node.js 22.4 或更新版本");
  }

  const target = await findTarget(port, values.draft, values.target, timeout);
  const value = await withPage(target.endpoint, timeout, async (send) => {
    if (command === "upload") {
      return upload(send, values.draft, values.library, await localFiles(paths));
    }
    const script = command === "run" ? await readFile(values.script, "utf8") : `
      XiumiBatch.open(${JSON.stringify(values.draft)});
      return {
        title: document.title, draft: location.hash,
        groups: document.querySelectorAll(".tn-paper-document-root .tn-comp-top-level").length,
      };`;
    return evaluate(send, values.draft, `${await loadBatch()}\n${script}`);
  });
  process.stdout.write(`${JSON.stringify({ target: target.id, value }, null, 2)}\n`);
}

main().catch((error) => {
  process.stderr.write(`${error.code ?? "CDP_FAILED"}: ${error.message}\n`);
  process.exitCode = 1;
});
