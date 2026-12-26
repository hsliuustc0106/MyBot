export const strings = {
  appTitle: "MyBot",
  sessionTitle: "对话",
  connecting: "连接中",
  connected: "已连接",
  disconnected: "已断开",
  composerPlaceholder: "输入消息",
  send: "发送",
  stop: "停止",
  retry: "重试",
  resend: "重发",
  clearHistory: "清空对话",
  streaming: "流式中",
  completed: "已完成",
  cancelled: "已取消",
  failed: "失败",
  unknown: "未知",
  unknownResult: "结果未知",
  sendFailed: "发送失败",
  missingLaunch: "缺少启动参数",
} as const;

export type StringKey = keyof typeof strings;
