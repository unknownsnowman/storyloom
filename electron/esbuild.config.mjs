/**
 * 构建脚本：直接调 **esbuild 的原生二进制**，不经 JS API。
 *
 * 为什么不用 `esbuild.build()`：JS API 会 `spawn` 子进程并捕获其输出，
 * 本机沙箱禁止这种管道式 spawn（`EPERM`）；而 CLI 直接继承 stdio 就能跑。
 * 顺带的好处是构建速度快，且不需要把 esbuild 的运行时代码引进来。
 *
 * 产物：
 * - `dist/main.cjs`      主进程（CommonJS + external electron）
 * - `dist/preload.cjs`   preload（同上）
 * - `dist/renderer.js`   渲染层（IIFE；`loadFile` 用 `<script src>` 引入）
 * - `dist/index.html` / `dist/workspace.css`
 */

import { execFileSync } from 'node:child_process';
import { copyFileSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const dist = path.join(root, 'dist');
const dev = process.argv.includes('--dev');

const esbuildBinary = path.join(
  root,
  'node_modules',
  '@esbuild',
  `${process.platform}-${process.arch}`,
  process.platform === 'win32' ? 'esbuild.exe' : path.join('bin', 'esbuild'),
);

const shared = ['--bundle', '--log-level=warning', '--target=chrome120', ...(dev ? [] : ['--minify'])];

function run(args) {
  execFileSync(esbuildBinary, args, { stdio: 'inherit', cwd: root });
}

mkdirSync(dist, { recursive: true });

run([
  ...shared,
  'src/main/index.ts',
  '--platform=node',
  '--format=cjs',
  '--target=node22',
  '--external:electron',
  '--outfile=dist/main.cjs',
]);

run([
  ...shared,
  'src/preload/index.ts',
  '--platform=node',
  '--format=cjs',
  '--target=node22',
  '--external:electron',
  '--outfile=dist/preload.cjs',
]);

run([...shared, 'src/renderer/main.tsx', '--platform=browser', '--format=iife', '--outfile=dist/renderer.js']);
run([...shared, 'src/renderer/reader.tsx', '--platform=browser', '--format=iife', '--outfile=dist/reader.js']);
run([...shared, 'src/renderer/panel.tsx', '--platform=browser', '--format=iife', '--outfile=dist/panel.js']);

copyFileSync(path.join(root, 'src/renderer/index.html'), path.join(dist, 'index.html'));
copyFileSync(path.join(root, 'src/renderer/reader.html'), path.join(dist, 'reader.html'));
copyFileSync(path.join(root, 'src/renderer/panel.html'), path.join(dist, 'panel.html'));
copyFileSync(path.join(root, 'src/renderer/styles/workspace.css'), path.join(dist, 'workspace.css'));
execFileSync(process.execPath, [
  path.join(root, 'node_modules/@tailwindcss/cli/dist/index.mjs'),
  '-i', 'src/renderer/styles/glass.css', '-o', 'dist/glass.css',
  ...(dev ? [] : ['--minify']),
], { stdio: 'inherit', cwd: root });

console.log('[build] dist/main.cjs · dist/preload.cjs · dist/renderer.js · dist/reader.js · index.html · reader.html · workspace.css · glass.css');
