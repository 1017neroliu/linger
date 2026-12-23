import { createHash } from "node:crypto";
import { existsSync, lstatSync, promises as fs } from "node:fs";
import { resolve, sep } from "node:path";
import {
  createReadTool,
  createEditTool,
  createWriteTool,
  createLsTool,
  createFindTool,
  createGrepTool,
  createBashTool,
  type ExtensionAPI,
} from "@earendil-works/pi-coding-agent";

// 只注册作用于本轮临时副本的 Pi 工具。扩展加载失败时没有内置工具可回退。
const commandPattern =
  /^(?:(?:(?:\.venv\/bin\/)?python3?\s+-m\s+(?:pytest|unittest|compileall)|(?:\.venv\/bin\/)?pytest)(?:\s+[\w./:-]+)*|(?:node|npm|npx)(?:\s+--?[-\w]+)*(?:\s+[\w./:@=-]+)*|git\s+(?:status|diff|log|show|grep)(?:\s+[\w./:@=-]+)*|(?:ls|find|pwd|wc|head|tail|grep)(?:\s+[\w./*?=-]+)*)$/;

function shellQuote(value: string) {
  return `'${value.replaceAll("'", "'\\\"'\\\"'")}'`;
}

export default function project(pi: ExtensionAPI) {
  const root = process.env.LINGER_PI_COPY;
  const approvalDir = process.env.LINGER_PI_APPROVAL_DIR;
  if (!root || !approvalDir) throw Error("未分配项目副本或审批目录");
  const original = process.env.LINGER_PI_ORIGINAL;
  const mounts = ["/usr", "/bin", "/lib", "/lib64", "/etc", "/sbin"]
    .filter((path) => existsSync(path))
    .map((path) => `--ro-bind ${path} ${path}`)
    .join(" ");
  const optionalMounts = [".git", ".venv", "node_modules"]
    .filter(
      (name) =>
        !!original &&
        existsSync(`${original}/${name}`) &&
        lstatSync(`${original}/${name}`).isDirectory(),
    )
    .map(
      (name) =>
        `--ro-bind ${shellQuote(`${original}/${name}`)} /workspace/${name}`,
    )
    .join(" ");
  const bash = createBashTool(root, {
    exposeSessionEnvironment: false,
    spawnHook: ({ command, cwd }) => ({
      command: `/usr/bin/bwrap --unshare-all --die-with-parent --new-session --clearenv --setenv HOME /tmp --setenv PATH /usr/bin:/bin --setenv LANG C.UTF-8 --tmpfs / ${mounts} --dev /dev --proc /proc --tmpfs /tmp --ro-bind ${shellQuote(root)} /workspace ${optionalMounts} --chdir /workspace /usr/bin/prlimit --cpu=60 --fsize=16777216 -- /bin/sh -c ${shellQuote(command)}`,
      cwd,
      env: {
        PATH: "/usr/bin:/bin",
        HOME: "/tmp",
        TMPDIR: "/tmp",
        LANG: "C.UTF-8",
      },
    }),
  });
  const failedReads = new Set<string>();
  for (const factory of [
    createReadTool,
    createLsTool,
    createFindTool,
    createGrepTool,
    createEditTool,
    createWriteTool,
  ]) {
    const tool = factory(root);
    pi.registerTool({
      name: `project_${tool.name}`,
      label: tool.label,
      description: tool.description,
      parameters: tool.parameters,
      async execute(id, input, signal, update) {
        const path = resolve(root, input.path ?? ".");
        if (path !== root && !path.startsWith(root + sep))
          throw Error("仅允许访问当前项目副本，超出根目录请重新授权");
        const single = process.env.LINGER_PI_FILE;
        if (
          single &&
          path !== resolve(root, single) &&
          !(path === root && ["ls", "find", "grep"].includes(tool.name))
        )
          throw Error("仅允许访问已指定的单个文件");
        const key = tool.name + ":" + path;
        if (tool.name === "read" && failedReads.has(key))
          throw Error("上次读取已失败，请先用 project_ls 核对位置");
        try {
          return await tool.execute(id, { ...input, path }, signal, update);
        } catch (err) {
          if (tool.name === "read") failedReads.add(key);
          throw err;
        }
      },
    });
  }
  if (process.env.LINGER_PI_FILE) return;
  const direct = process.env.LINGER_PI_DIRECT === "1";
  const rejected = new Set<string>();
  pi.registerTool({
    name: "project_bash",
    label: "project_bash",
    description:
      "授权副本内可用 pwd、date、ls、find . -name、grep。复杂筛选使用 project_find 或 project_grep。" +
      (direct ? "禁止其他命令。" : "测试和构建检查需另行审批。"),
    parameters: bash.parameters,
    async execute(id, input, signal, update) {
      const command = String(input.command ?? "").trim();
      if (rejected.has(command))
        throw Error("此命令已拒绝，请改用其他可用工具");
      if (/^(?:ls|pwd|date|find|grep)(?:\s|$)/.test(command)) {
        rejected.add(command);
        const parts = command.split(/\s+/);
        if (parts.some((p) => p.startsWith("/") || p.split("/").includes("..")))
          throw Error("超出根目录，请先让用户授权上一级目录");
        if (
          !/^(?:date|pwd|ls(?: +[\w.\-\/]+)?|find +\.(?: +-name +[\w.*?-]+)?|grep +[\w\u3400-\u9fff.-]+(?: +[\w.\/-]+)?)$/.test(
            command,
          ) ||
          /[\n\r]/.test(command)
        )
          throw Error(
            "只读命令参数不支持，请使用 project_find 或 project_grep",
          );
        if (parts[0] === "date" || parts[0] === "pwd") {
          rejected.delete(command);
          return {
            content: [
              {
                type: "text" as const,
                text:
                  parts[0] === "date" ? new Date().toISOString() : "/workspace",
              },
            ],
            details: {},
          };
        }
        if (parts[0] === "grep" && parts[1].startsWith("-"))
          throw Error("请使用 project_grep");
        const actual =
          parts[0] === "grep"
            ? `grep -rnF -- ${parts[1]} ${parts[2] || "."}`
            : parts[0] === "find" && parts[3]
              ? `find . -name '${parts[3]}'`
              : command;
        const result = await bash.execute(
          id,
          { command: actual, timeout: 15 },
          signal,
          update,
        );
        rejected.delete(command);
        return result;
      }
      if (direct) throw Error("命令不在白名单，请使用只读检索工具");
      if (!commandPattern.test(command) || /[;&|`$()<>\n\r]/.test(command))
        throw Error(
          "只允许测试、构建检查、目录查看和只读 Git 命令，禁止 Shell 拼接",
        );
      const key = createHash("sha256")
        .update(id + "\0" + command)
        .digest("hex")
        .slice(0, 32);
      await fs.mkdir(approvalDir, { recursive: true });
      const request = `${approvalDir}/${key}.request`;
      const decision = `${approvalDir}/${key}.decision`;
      await fs.writeFile(request, command, "utf8");
      try {
        while (!signal.aborted) {
          try {
            const value = await fs.readFile(decision, "utf8");
            if (value !== "allow") throw Error("用户拒绝了命令执行");
            break;
          } catch (error) {
            if (
              error instanceof Error &&
              error.message === "用户拒绝了命令执行"
            )
              throw error;
            await new Promise((resolve) => setTimeout(resolve, 50));
          }
        }
        if (signal.aborted) throw Error("命令已取消");
        return await bash.execute(id, { command, timeout: 90 }, signal, update);
      } finally {
        await fs.rm(request, { force: true });
        await fs.rm(decision, { force: true });
      }
    },
  });
}
