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
    walk(group, (key, value, path) => {
      if (/^txt\d+$/.test(key) && typeof value?.text === "string") {
        slots.push({ path, field: "text", sample: value.text.slice(0, 120) });
      }
      if (/^img\d+$/.test(key) && typeof value?.src === "string") {
        slots.push({ path, field: "src" });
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

    return Object.freeze({
      describe: () => trace("describe", { modelGroups: baseline.length }, () => baseline.map(groupSummary)),
      snapshot: () => trace("snapshot", { modelGroups: baseline.length }, () => JSON.parse(original)),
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
      }, () => {
        if (applied) throw new BatchError("ALREADY_APPLIED", "本次已写入，请重新打开批量会话");
        requireCurrent(original);
        if (!Number.isInteger(start) || !Number.isInteger(removeCount) ||
            start < 0 || removeCount < 0 || start + removeCount > items.length ||
            !Array.isArray(groups) || groups.length === 0) {
          throw new BatchError("INVALID_RANGE", "请提供有效的替换范围及待写入的模板组件");
        }

        const inserted = JSON.parse(serialize(groups));
        const used = new Set();
        walk(items, (key, value) => { if (key === "_$uuid") used.add(value); });
        for (const group of inserted) {
          if (!group?._comp?._$uuid) throw new BatchError("MISSING_COMPONENT_ID", "写入项缺少原生组件标识");
          walk(group, (key, value) => {
            if (key !== "_$uuid") return;
            if (typeof value !== "string" || used.has(value)) {
              throw new BatchError("INVALID_COMPONENT_ID", "写入项含无效或重复的组件标识，请逐组重新 clone");
            }
            used.add(value);
          });
        }

        const removed = items.slice(start, start + removeCount);
        const next = serialize([...items.slice(0, start), ...inserted, ...items.slice(start + removeCount)]);
        desk.$apply(() => {
          items.splice(start, removeCount, ...inserted);
          applied = { start, removed, count: inserted.length, next };
        });
        return { start, removed: removed.length, inserted: inserted.length };
      }),
      rollback: () => trace("rollback", { start: applied?.start ?? null }, () => {
        if (!applied) throw new BatchError("NOT_APPLIED", "本次尚未写入");
        const { start, removed, count, next } = applied;
        requireCurrent(next);
        desk.$apply(() => { items.splice(start, count, ...removed); });
        applied = undefined;
        return { start, restored: removed.length };
      }),
    });
  }

  globalThis.XiumiBatch = Object.freeze({
    open,
    escapeText,
    log: () => JSON.parse(JSON.stringify(journal)),
  });
})();
