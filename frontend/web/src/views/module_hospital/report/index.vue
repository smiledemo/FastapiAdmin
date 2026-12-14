<template>
  <section v-loading="loading">
    <p v-if="loadFailed" role="alert">
      统计报告加载失败。<ElButton link @click="load(offset)">重试</ElButton>
    </p>
    <ElButton v-if="options?.can_create" type="primary" @click="openForm">生成报告</ElButton>
    <p v-if="!loading && !loadFailed && !reports.length">暂无可查看的报告。</p>
    <ul v-else class="reports">
      <li v-for="report in reports" :key="report.version_id">
        <strong>{{ report.title }}</strong>
        <p>档案版本 #{{ report.version_id }} · {{ states[report.state] || report.state }}</p>
        <ElButton v-if="report.can_attach" :disabled="busy" @click="finish(report.version_id)"
          >登记报告原件</ElButton
        >
        <ElButton @click="emit('archive', report.version_id)">打开档案</ElButton>
      </li>
    </ul>
    <div v-if="offset || more">
      <ElButton :disabled="loading || !offset" @click="load(offset - 50)">上一页</ElButton>
      <ElButton :disabled="loading || !more" @click="load(offset + 50)">下一页</ElButton>
    </div>
    <ElDialog
      v-model="formOpen"
      width="min(94vw, 700px)"
      title="生成统计报告"
      :close-on-click-modal="false"
      :before-close="closeForm"
    >
      <ElForm :disabled="busy" label-position="top" @submit.prevent="generate">
        <ElFormItem label="报告名称"><ElInput v-model="form.title" maxlength="150" /></ElFormItem>
        <div class="fields">
          <ElFormItem v-if="canReconcile" label="报告模板">
            <ElSelect v-model="template">
              <ElOption label="业务统计" value="business" />
              <ElOption label="院省差异" value="reconciliation" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem v-if="template === 'reconciliation'" label="范围参考报送批次编号">
            <ElInputNumber v-model="submissionId" :min="1" :precision="0" :controls="false" />
          </ElFormItem>
          <ElFormItem label="报告周期">
            <ElSelect v-model="form.period">
              <ElOption
                v-for="(label, period) in periods"
                :key="period"
                :value="period"
                :label="label"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem :label="form.period === 'custom' ? '开始日' : '周期内日期'">
            <ElDatePicker v-model="form.anchor" type="date" value-format="YYYY-MM-DD" />
          </ElFormItem>
          <ElFormItem v-if="form.period === 'custom'" label="结束日">
            <ElDatePicker v-model="form.through" type="date" value-format="YYYY-MM-DD" />
          </ElFormItem>
          <ElFormItem label="数据截止日">
            <ElDatePicker v-model="form.cutoff" type="date" value-format="YYYY-MM-DD" />
          </ElFormItem>
          <ElFormItem label="归属科室">
            <ElSelect v-model="form.owner_dept_id" filterable>
              <ElOption
                v-for="item in options?.departments"
                :key="item.id"
                :value="item.id"
                :label="item.name"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="校区">
            <ElSelect v-model="form.campus_id" placeholder="未指定校区" clearable>
              <ElOption
                v-for="item in options?.campuses"
                :key="item.id"
                :value="item.id"
                :label="item.name"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="报告密级">
            <ElSelect v-model="form.classification">
              <ElOption
                v-for="(label, value) in levels.slice(0, (options?.max_classification ?? 0) + 1)"
                :key="value"
                :value="value"
                :label="label"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="档案目录">
            <ElSelect v-model="form.directory_id" filterable>
              <ElOption
                v-for="item in directories"
                :key="item.id"
                :value="item.id"
                :label="item.name"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="档案分类">
            <ElSelect v-model="form.category_id" filterable>
              <ElOption
                v-for="item in categories"
                :key="item.id"
                :value="item.id"
                :label="item.name"
              />
            </ElSelect>
          </ElFormItem>
        </div>
        <p v-if="template === 'reconciliation'">
          按参考报送批次确定机构、通道、数据集、执行范围、表和粒度。科室和校区用于归档。
        </p>
        <p v-else>统计所选科室、校区内当前有权查看的记录。指定校区时仅纳入该校区单独归属的来源。</p>
        <ElFormItem label="优势"
          ><ElInput v-model="form.advantages" type="textarea" maxlength="1500"
        /></ElFormItem>
        <ElFormItem label="问题"
          ><ElInput v-model="form.problems" type="textarea" maxlength="1500"
        /></ElFormItem>
        <ElFormItem label="整改建议"
          ><ElInput v-model="form.recommendations" type="textarea" maxlength="1500"
        /></ElFormItem>
        <ElButton type="primary" native-type="submit" :loading="busy">生成档案草稿</ElButton>
      </ElForm>
    </ElDialog>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { api, newKey } from "../archive/intake";

type Named = { id: number; name: string };
type Options = {
  can_create: boolean;
  max_classification: number;
  departments: Named[];
  campuses: Named[];
};
type Report = { version_id: number; title: string; state: string; can_attach: boolean };
const emit = defineEmits<{ archive: [versionId: number] }>();
const periods = {
  day: "日报",
  week: "周报",
  month: "月报",
  quarter: "季报",
  year: "年报",
  custom: "指定日期",
};
const levels = ["普通", "内部", "高敏感"];
const states: Record<string, string> = {
  draft: "草稿或审核中",
  published: "已发布",
  frozen: "已归档",
};
const options = ref<Options>();
const reports = ref<Report[]>([]);
const directories = ref<Named[]>([]);
const categories = ref<Named[]>([]);
const offset = ref(0);
const more = ref(false);
const loading = ref(false);
const loadFailed = ref(false);
const busy = ref(false);
const formOpen = ref(false);
const canReconcile = ref(false);
const template = ref("business");
const submissionId = ref<number>();
const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(new Date());
const form = reactive({
  title: "",
  period: "day",
  anchor: today,
  through: "",
  cutoff: today,
  owner_dept_id: undefined as number | undefined,
  campus_id: undefined as number | undefined,
  directory_id: undefined as number | undefined,
  category_id: undefined as number | undefined,
  classification: 0,
  advantages: "",
  problems: "",
  recommendations: "",
});
let pending: { payload: string; key: string } | undefined;

function closeForm(done: () => void) {
  if (!busy.value) done();
}

async function load(start: number) {
  loading.value = true;
  loadFailed.value = false;
  try {
    const [page, intake] = await Promise.all([
      api<{ items: Report[]; has_more: boolean; can_reconcile: boolean }>("/reports", {
        params: { offset: start },
      }),
      options.value ? Promise.resolve(options.value) : api<Options>("/archives/intake-options"),
    ]);
    reports.value = page.items;
    more.value = page.has_more;
    offset.value = start;
    options.value = intake;
    canReconcile.value = page.can_reconcile;
    if (!canReconcile.value) template.value = "business";
  } catch {
    loadFailed.value = true;
  } finally {
    loading.value = false;
  }
}

async function catalog(name: string) {
  const rows: Named[] = [];
  for (let offset = 0; ; offset += 50) {
    const page = await api<Named[]>("/archives/" + name, { params: { offset } });
    rows.push(...page);
    if (page.length < 50) return rows;
  }
}

async function openForm() {
  if (busy.value) return;
  busy.value = true;
  try {
    [directories.value, categories.value] = await Promise.all([
      catalog("directories"),
      catalog("categories"),
    ]);
    formOpen.value = true;
  } finally {
    busy.value = false;
  }
}

async function attach(versionId: number) {
  const path = "/reports/" + versionId + "/attach";
  let result = await api<{ ready: boolean }>(path, { method: "post" });
  if (!result.ready) result = await api<{ ready: boolean }>(path, { method: "post" });
  if (result.ready) {
    ElMessage.success("报告原件已登记，请在档案中完成校对、审核与发布。");
    emit("archive", versionId);
  }
}

async function finish(versionId: number) {
  if (busy.value) return;
  busy.value = true;
  try {
    await attach(versionId);
  } finally {
    busy.value = false;
    await load(offset.value);
  }
}

async function generate() {
  if (busy.value) return;
  if (
    !form.title.trim() ||
    !form.anchor ||
    !form.cutoff ||
    !form.owner_dept_id ||
    !form.directory_id ||
    !form.category_id ||
    (form.period === "custom" && !form.through)
  ) {
    ElMessage.warning("请填写报告名称、日期、科室、档案目录和档案分类。");
    return;
  }
  if (template.value === "reconciliation" && !submissionId.value) {
    ElMessage.warning("请填写范围参考报送批次编号。");
    return;
  }
  const data = {
    ...form,
    ...(template.value === "reconciliation" && {
      reconciliation_submission_id: submissionId.value,
    }),
    campus_id: form.campus_id || null,
    through: form.period === "custom" ? form.through : null,
  };
  const payload = JSON.stringify(data);
  if (pending?.payload !== payload) pending = { payload, key: newKey() };
  busy.value = true;
  try {
    const result = await api<{ version_id: number }>("/reports", {
      method: "post",
      data,
      headers: { "Idempotency-Key": pending.key },
    });
    formOpen.value = false;
    pending = undefined;
    await attach(result.version_id);
  } finally {
    busy.value = false;
    await load(0);
  }
}

onMounted(() => load(0));
</script>

<style scoped>
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 0 16px;
}

.reports {
  display: grid;
  gap: 12px;
  padding: 0;
  list-style: none;
}

.reports li {
  padding: 12px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 6px;
}

:deep(.el-date-editor.el-input) {
  width: 100%;
}
</style>
