/**
 * electron-builder 配置（E5：Windows 安装包）。
 *
 * 只打**客户端**：后端（Python + PostgreSQL）仍按 docs/SETUP.md 部署。
 * 这个文件就是"安装包到底装了什么"的唯一说明来源：
 *
 * - `files` 只带构建产物（`dist/`）与精简 package.json，
 *   源码/测试/开发脚本不进包（体积与攻击面都小）
 * - `asar` 打开：前端 bundle 与 HTML 打成归档，路径仍走 `__dirname`
 * - 装成"可改目录 + 不强制单用户"：作者可能想装到 D 盘，也可能多账号
 * - `requestedExecutionLevel=asInvoker`：不请求管理员提权，装到用户目录也能跑
 */

// 配置用 `.cjs`：本包 `"type": "module"`，`.js` 会被当 ESM（`module` 未定义）
module.exports = {
  appId: 'com.wenmo.desktop',
  productName: '文墨',
  copyright: 'Copyright © 文墨 WenMo',
  directories: {
    output: 'dist-release',
    buildResources: 'build',
  },
  // 产物目录与 dev 态一致（main.cjs 用 __dirname 找 index.html）
  files: ['dist/**/*', 'package.json', '!**/*.map'],
  asar: true,
  compression: 'normal',
  win: {
    target: [{ target: 'nsis', arch: ['x64'] }],
    requestedExecutionLevel: 'asInvoker',
    artifactName: 'WenMo-Setup-${version}.${ext}',
  },
  nsis: {
    oneClick: false,
    perMachine: false,
    allowToChangeInstallationDirectory: true,
    createDesktopShortcut: true,
    createStartMenuShortcut: true,
    shortcutName: '文墨',
    uninstallDisplayName: '文墨 WenMo',
    // 卸载时保留用户数据（作者的作品在服务端，但本地布局/浮窗坐标想留着）
    deleteAppDataOnUninstall: false,
  },
};
