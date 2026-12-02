/* 冷链跨段 · 扣留匣 */
(function () {
  // 扣留页只认释态灯：假释不得涂成已释。
  CS.bindPage({
    active: 'holds',
    apiBase: '/api/holds',
    preferredKeys: ['id', 'box_code', 'reason', 'display_status', 'lamp_text', 'placed_at', 'released_at'],
    formMap: {
      status: (v) => v || '扣留中',
    },
  });
})();
