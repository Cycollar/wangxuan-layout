(() => {
  "use strict";

  const journal = [];
  const runId = crypto.randomUUID();

  class BatchError extends Error {
    constructor(code, message, metrics = {}) {
      super(message);
      this.code = code;
      this.metrics = metrics;
    }
  }

  function trace(stage, metrics, operation) {
    const event = {
      id: `${runId}-${journal.length + 1}`,
      time: new Date().toISOString(),
      stage,
    };
    try {
      const result = operation();
      journal.push({ ...event, status: "ok", metrics });
      return result;
    } catch (error) {
      const known = error instanceof BatchError;
      journal.push({
        ...event,
        status: "error",
        code: known ? error.code : "UNEXPECTED_ERROR",
        metrics: known ? { ...metrics, ...error.metrics } : metrics,
      });
      throw error;
    }
  }

  function locate(expectedHash) {
    if (location.hostname !== "xiumi.us" ||
        !/^\/studio\/v5\/?$/.test(location.pathname) ||
        !/^#\/paper\/for\/[^/]+\/cube\/[^/]+\/?$/.test(expectedHash) ||
        location.hash !== expectedHash) {
      throw new BatchError("WRONG_DRAFT", "当前标签页与指定的秀米草稿地址不一致");
    }

    const papers = document.querySelectorAll(".tn-paper-document-root");
    const desks = document.querySelectorAll(".tn-editing-desk");
    if (papers.length !== 1 || desks.length !== 1 || !globalThis.angular?.element) {
      throw new BatchError("EDITOR_UNRECOGNIZED", "未识别到唯一的 AngularJS 图文编辑器", {
        paperRoots: papers.length, editorDesks: desks.length,
      });
    }
    const scope = (node) => angular.element(node).scope();
    const paper = papers[0];
    const comp = scope(paper)?.comp;
    const desk = scope(desks[0]);
    const roots = [...paper.querySelectorAll(".tn-comp-top-level")];
    const layerNode = roots[0]?.parentElement;
    const items = layerNode && scope(layerNode)?.cellGroupItems;
    const layers = comp?.pages?.flatMap((page) => page.layers ?? []);
    if (!Array.isArray(items) || roots.length !== items.length ||
        roots.some((root) => root.parentElement !== layerNode) ||
        !layers?.some((layer) => layer.comps?.items === items) ||
        !desk?.deskCtrl?.showData?.cubes?.includes(comp) ||
        typeof desk.$apply !== "function") {
      throw new BatchError("MODEL_MISMATCH", "正文组件与画布未匹配，请先插入模板组件并核对编辑器版本", {
        canvasGroups: roots.length, modelGroups: Array.isArray(items) ? items.length : null,
      });
    }
    return { desk, items };
  }

  function walk(value, visit, path = []) {
    if (!value || typeof value !== "object") return;
    for (const [key, child] of Object.entries(value)) {
      const nextPath = [...path, Array.isArray(value) ? Number(key) : key];
      visit(key, child, nextPath);
      walk(child, visit, nextPath);
    }
  }

  function groupSummary(group, index) {
    const slots = [];
    const template = document.createElement("template");
    walk(group, (key, value, path) => {
      const branch = path.lastIndexOf("items");
      const position = { index: slots.length, path };
      if (branch >= 0 && Number.isInteger(path[branch + 1])) {
        position.itemPath = path.slice(0, branch + 2);
      }
      if (/^txt\d+$/.test(key) && typeof value?.text === "string") {
        template.innerHTML = value.text;
        slots.push({
          ...position, kind: "text", field: "text", sample: value.text.slice(0, 120),
          plain: template.content.textContent.trim().slice(0, 40),
          characters: [...template.content.textContent.trim()].length,
          paragraphs: template.content.querySelectorAll("p").length,
        });
      } else if (/^img\d+$/.test(key) && typeof value?.src === "string") {
        slots.push({ ...position, kind: "image", field: "src" });
      }
    });
    return { index, template: group?._comp?.tplId ?? null, slots };
  }

  const serialize = (value) => JSON.stringify(value, (key, child) =>
    key === "$$hashKey" ? undefined : child);

  function cloneGroup(group) {
    return JSON.parse(JSON.stringify(group, (key, value) => {
      if (key === "$$hashKey") return undefined;
      if (key === "_$uuid") return `comp-${crypto.randomUUID().replaceAll("-", "").slice(0, 16)}`;
      return value;
    }));
  }

  function escapeText(text) {
    const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
    return String(text).replace(/[&<>"']/g, (character) => entities[character]);
  }

  async function fingerprint(items) {
    const content = JSON.stringify(items, (key, value) => {
      if (key === "$$hashKey" || key === "_$uuid") return undefined;
      if (!value || typeof value !== "object" || Array.isArray(value)) return value;
      return Object.fromEntries(Object.keys(value).sort().map((name) => [name, value[name]]));
    });
    const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(content));
    const sha256 = [...new Uint8Array(bytes)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
    return { groups: items.length, sha256 };
  }

  function prepareRanges(items, operations, allowRemoval = false) {
    if (!Array.isArray(operations) || operations.length === 0) {
      throw new BatchError("INVALID_RANGE", "请提供至少一个替换范围");
    }
    const ranges = operations.map((operation) => {
      const { start, removeCount, groups } = operation ?? {};
      if (!Number.isInteger(start) || !Number.isInteger(removeCount) ||
          start < 0 || removeCount < 0 || start + removeCount > items.length ||
          !Array.isArray(groups) || (!groups.length && !allowRemoval)) {
        throw new BatchError("INVALID_RANGE", "请提供有效的替换范围及待写入的模板组件");
      }
      return { start, removeCount, inserted: JSON.parse(serialize(groups)) };
    });
    ranges.sort((left, right) => left.start - right.start);

    const used = new Set();
    walk(items, (key, value) => { if (key === "_$uuid") used.add(value); });
    let previous;
    for (const range of ranges) {
      if (previous && (range.start === previous.start || range.start < previous.start + previous.removeCount)) {
        throw new BatchError("OVERLAPPING_RANGES", "替换范围重叠或共用起点，请按原始组件下标重新生成计划");
      }
      previous = range;
      for (const group of range.inserted) {
        if (!group?._comp?._$uuid) throw new BatchError("MISSING_COMPONENT_ID", "写入项缺少原生组件标识");
        walk(group, (key, value) => {
          if (key !== "_$uuid") return;
          if (typeof value !== "string" || used.has(value)) {
            throw new BatchError("INVALID_COMPONENT_ID", "写入项含无效或重复的组件标识，请逐组重新 clone");
          }
          used.add(value);
        });
      }
    }
    return ranges;
  }

  function open(expectedHash) {
    const metrics = {};
    const { desk, items, original, baseline } = trace("open", metrics, () => {
      const { desk, items } = locate(expectedHash);
      metrics.modelGroups = items.length;
      const original = serialize(items);
      return { desk, items, original, baseline: JSON.parse(original) };
    });
    let applied;

    function requireCurrent(snapshot) {
      const current = locate(expectedHash);
      if (current.desk !== desk || current.items !== items || serialize(items) !== snapshot) {
        throw new BatchError("STALE_DRAFT", "草稿已发生其他改动，请重新读取正文再生成替换计划");
      }
    }

    function write(operations, singleRange = false, allowRemoval = false) {
      if (applied) throw new BatchError("ALREADY_APPLIED", "本次已写入，请重新打开批量会话");
      requireCurrent(original);
      const ranges = prepareRanges(items, operations, allowRemoval);
      const before = items.slice();
      const nextItems = before.slice();
      for (const { start, removeCount, inserted } of [...ranges].reverse()) {
        nextItems.splice(start, removeCount, ...inserted);
      }
      const changes = ranges.map(({ start, removeCount, inserted }) => ({
        start, removed: removeCount, inserted: inserted.length,
      }));
      const next = serialize(nextItems);
      desk.$apply(() => {
        items.splice(0, items.length, ...nextItems);
        applied = { before, next, changes, singleRange };
      });
      return singleRange ? changes[0] : changes;
    }

    return Object.freeze({
      describe: () => trace("describe", { modelGroups: baseline.length }, () => baseline.map(groupSummary)),
      inspect: (index) => trace("inspect", { sourceIndex: Number.isInteger(index) ? index : null }, () => {
        if (!Number.isInteger(index) || index < 0 || index >= baseline.length) {
          throw new BatchError("INVALID_RANGE", "请提供有效的顶层组下标");
        }
        return JSON.parse(serialize(baseline[index]));
      }),
      snapshot: () => trace("snapshot", { modelGroups: baseline.length }, () => JSON.parse(original)),
      fingerprint: () => fingerprint(baseline),
      clone: (index) => trace("clone", { sourceIndex: Number.isInteger(index) ? index : null }, () => {
        const group = baseline[index];
        if (!Number.isInteger(index) || !group?._comp?._$uuid) {
          throw new BatchError("TEMPLATE_GROUP_INVALID", "无法识别作为模板的组件组");
        }
        return cloneGroup(group);
      }),
      apply: (start, removeCount, groups) => trace("apply", {
        start: Number.isInteger(start) ? start : null,
        removeCount: Number.isInteger(removeCount) ? removeCount : null,
        insertCount: Array.isArray(groups) ? groups.length : null,
      }, () => write([{ start, removeCount, groups }], true)),
      batch: (operations) => trace("batch", {
        rangeCount: Array.isArray(operations) ? operations.length : null,
      }, () => write(operations)),
      // Move only the two verified native favorites. Never rewrite unrelated groups.
      footer: (indices, pair) => trace("batch", {rangeCount: 3}, () => {
        if (new Set(indices).size !== 2 || indices.length !== 2 || pair.length !== 2)
          throw new BatchError("INVALID_RANGE", "请核对落款及名片");
        return write([...indices.map(start => ({start, removeCount: 1, groups: []})),
          {start: baseline.length, removeCount: 0, groups: pair}], false, true);
      }),
      rollback: () => trace("rollback", {
        start: applied?.singleRange ? applied.changes[0].start : null,
        rangeCount: applied?.changes.length ?? null,
      }, () => {
        if (!applied) throw new BatchError("NOT_APPLIED", "本次尚未写入");
        const { before, next, changes, singleRange } = applied;
        requireCurrent(next);
        desk.$apply(() => {
          items.splice(0, items.length, ...before);
          applied = undefined;
        });
        const restored = changes.reduce((count, change) => count + change.removed, 0);
        return singleRange ? { start: changes[0].start, restored } : { ranges: changes.length, restored };
      }),
    });
  }

  globalThis.XiumiBatch = Object.freeze({
    open,
    cloneGroup,
    escapeText,
    log: (start = 0) => JSON.parse(JSON.stringify(journal.slice(start))),
  });
})();
