<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">案例归因台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">本地文本分类模型根据标注案例判断问题归属类别，展示判断依据，并将低置信度预测交给人工复核。</span>
      </header>
      <RouterView :key="$route.path" />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "案例登记", path: "/case" }, { label: "分类树", path: "/category" }, { label: "标注样本", path: "/annotation" }, { label: "模型版本", path: "/model" }, { label: "预测结果", path: "/prediction" }, { label: "置信度规则", path: "/confidence" }, { label: "人工复核", path: "/review" }, { label: "纠错反馈", path: "/feedback" }, { label: "性能指标", path: "/metric" }, { label: "指标结算单", path: "/settlement" }, { label: "实体提取", path: "/entity" }, { label: "关键词映射", path: "/keyword" }, { label: "批量处理", path: "/batch" }, { label: "数据来源", path: "/source" }, { label: "导出报告", path: "/export" }, { label: "审计追踪", path: "/audit" }, { label: "阈值配置", path: "/threshold" }, { label: "重训触发", path: "/retrain" }, { label: "对比视图", path: "/comparison" }, { label: "标签建议", path: "/tag" }, { label: "超时提醒", path: "/overdue" }]
</script>
