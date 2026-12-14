<template>
  <section>
    <ElButton :loading="loading" @click="loadPrepared">选择山东省 2026 值域</ElButton>
    <template v-if="prepared">
      <p>已校验原件摘要。以下为复核候选，仅带入编码与名称，停用状态、含义及日期须对照原文补充。</p>
      <div class="line">
        <ElSelect
          v-model="selected"
          filterable
          placeholder="搜索值域名称或编号"
          style="width: min(100%, 470px)"
        >
          <ElOption
            v-for="f in prepared.candidates"
            :key="f.file"
            :value="f.file"
            :label="f.file + ' · ' + f.entries.length + ' 项'"
          />
        </ElSelect>
        <ElButton :disabled="!candidate || !!rows.length" @click="usePrepared">带入空表</ElButton>
      </div>
      <p v-if="candidate">
        {{ candidate.sheet }} · {{ candidate.code_column }} → {{ candidate.title_column }} ·
        原件摘要 {{ candidate.sha256 }}
      </p>
      <details>
        <summary>需人工复核的文件（{{ prepared.pending.length }}）</summary>
        <ElTable :data="prepared.pending" max-height="300"
          ><ElTableColumn prop="file" label="来源文件" /><ElTableColumn
            prop="reason"
            label="待复核原因"
          /><ElTableColumn label="原行号"
            ><template #default="{ row }">{{
              row.findings?.map((f: { row: number }) => f.row).join("、")
            }}</template></ElTableColumn
          ></ElTable
        >
      </details>
    </template>
    <p>可逐行编辑，或从 Excel 选择工作表、首行及编码列。请核对格式化编码，前导零按显示文本保留。</p>
    <input type="file" accept=".xlsx,.xls" multiple aria-label="选择字典分卷" @change="read" />
    <div v-if="volumes.length" class="line">
      <label
        >分卷
        <ElSelect :model-value="volumeIndex" :loading="reading" @change="selectVolume">
          <ElOption
            v-for="(file, index) in volumes"
            :key="index"
            :value="index"
            :label="file.name"
          />
        </ElSelect>
      </label>
      <span v-if="importedCount">已追加 {{ importedCount }} 个工作表区间</span>
    </div>
    <div v-if="names.length && !reading" class="line">
      <ElSelect v-model="sheet" placeholder="工作表"
        ><ElOption v-for="n in names" :key="n" :value="n" :label="n"
      /></ElSelect>
      <label>首条数据行 <ElInputNumber v-model="first" :min="1" :precision="0" /></label>
      <label
        >末条数据行 <ElInputNumber v-model="last" :min="1" :precision="0" placeholder="默认为末行"
      /></label>
      <ElSelect v-model="code" placeholder="编码列"
        ><ElOption v-for="(n, i) in columns" :key="i" :label="n" :value="i"
      /></ElSelect>
      <ElSelect v-model="name" placeholder="名称列"
        ><ElOption v-for="(n, i) in columns" :key="i" :label="n" :value="i"
      /></ElSelect>
      <ElButton @click="append">追加到表格</ElButton>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <div class="line">
      <strong>共 {{ rows.length }} 项</strong
      ><ElInput v-model.trim="keyword" clearable placeholder="查编码或名称" @input="page = 1" />
      <ElButton @click="add">新增编码</ElButton>
      <ElCheckbox v-model="issues" @change="page = 1"
        >仅看异常（{{ problems.size }} 行）</ElCheckbox
      >
    </div>
    <div v-if="keyword && !issues && filtered.length" class="line">
      <ElSelect v-model="batchStatus" aria-label="批量设置状态">
        <ElOption label="标为有效" value="active" />
        <ElOption label="标为停用" value="retired" />
      </ElSelect>
      <ElPopconfirm
        :title="'确认修改全部 ' + filtered.length + ' 条匹配记录的状态？'"
        @confirm="applyStatus"
      >
        <template #reference><ElButton>批量设置匹配项状态</ElButton></template>
      </ElPopconfirm>
    </div>
    <article v-for="{ row, i } in filtered.slice((page - 1) * 10, page * 10)" :key="i" class="line">
      <span>#{{ i + 1 }}</span
      ><span v-if="problems.has(i)" class="problem">{{ problems.get(i)?.join("、") }}</span>
      <ElInput v-model.trim="row.code" placeholder="编码" /><ElInput
        v-model.trim="row.title"
        placeholder="名称"
      /><ElInput v-model.trim="row.meaning" placeholder="含义" />
      <ElSelect v-model="row.status"
        ><ElOption label="有效" value="active" /><ElOption label="停用" value="retired"
      /></ElSelect>
      <label>开始 <ElInput v-model="row.data_from" type="date" /></label
      ><label>截止 <ElInput v-model="row.data_until" type="date" /></label>
      <ElButton link type="danger" @click="rows.splice(i, 1)">删除</ElButton>
    </article>
    <ElPagination
      v-model:current-page="page"
      :total="filtered.length"
      :page-size="10"
      layout="total,prev,pager,next"
    />
  </section>
</template>
<script setup lang="ts">
import { computed, ref, shallowRef } from "vue";
import { api } from "../archive/intake";
import { entryProblems, type Entry } from "./standard-form";
import type { WorkBook } from "xlsx";
const rows = defineModel<Entry[]>({ required: true });
const keyword = ref(""),
  issues = ref(false),
  page = ref(1);
const book = shallowRef<WorkBook>(),
  xlsx = shallowRef<typeof import("xlsx")>(),
  sheet = ref(""),
  code = ref(0),
  name = ref(1),
  first = ref(2),
  last = ref<number>(),
  error = ref("");
const volumes = shallowRef<File[]>([]);
const volumeIndex = ref(0),
  reading = ref(false);
const imported = new Map<File, { sheet: string; start: number; end: number }[]>();
const importedCount = ref(0);
const batchStatus = ref("retired");
let loadAttempt = 0;
type Prepared = {
  file: string;
  sheet: string;
  sha256: string;
  code_column: string;
  title_column: string;
  entries: { code: string; title: string; row: number }[];
};
const loading = ref(false),
  selected = ref(""),
  prepared = shallowRef<{ candidates: Prepared[]; pending: object[] }>();
const candidate = computed(() => prepared.value?.candidates.find((c) => c.file === selected.value));
const emit = defineEmits<{ source: [note: string] }>();
async function loadPrepared() {
  loading.value = true;
  error.value = "";
  try {
    prepared.value = await api("/integration/standard-code-sets/sources/shandong-2026");
  } catch {
    error.value = "请核对值域清单部署、文件摘要和当前权限。";
  } finally {
    loading.value = false;
  }
}
function usePrepared() {
  const c = candidate.value;
  if (!c || rows.value.length) return;
  rows.value = c.entries.map(({ code, title }) => ({ code, title, status: "active" }));
  page.value = 1;
  keyword.value = "";
  issues.value = false;
  emit("source", c.file + " · " + c.sheet + " · SHA-256 " + c.sha256);
}
const names = computed(() => book.value?.SheetNames ?? []);
const worksheet = computed(() => book.value?.Sheets[sheet.value]);
const bounds = computed(() => {
  const ref = worksheet.value?.["!ref"];
  return ref && xlsx.value ? xlsx.value.utils.decode_range(ref) : undefined;
});
function cellText(row: number, column: number) {
  const lib = xlsx.value;
  const cell = lib && worksheet.value?.[lib.utils.encode_cell({ r: row, c: column })];
  return cell && lib ? lib.utils.format_cell(cell).trim() : "";
}
const columns = computed(() =>
  Array.from(
    { length: Math.min(16384, (bounds.value?.e.c ?? -1) + 1) },
    (_, index) =>
      (xlsx.value?.utils.encode_col(index) ?? "") +
      " · " +
      cellText(Math.max(0, (first.value ?? 1) - 2), index)
  )
);
async function read(event: Event) {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  input.value = "";
  if (!files.length) return;
  volumes.value = Array.from(new Set([...volumes.value, ...files]));
  await selectVolume(volumes.value.indexOf(files[0]!));
}
async function selectVolume(index: number) {
  const file = volumes.value[index];
  if (!file) return;
  const attempt = ++loadAttempt;
  volumeIndex.value = index;
  error.value = "";
  book.value = undefined;
  reading.value = true;
  try {
    if (file.size > 32 * 1024 * 1024) throw Error();
    const lib = await import("xlsx");
    const loaded = lib.read(await file.arrayBuffer(), { type: "array", cellText: true });
    if (attempt !== loadAttempt) return;
    xlsx.value = lib;
    book.value = loaded;
    sheet.value = loaded.SheetNames[0] ?? "";
    first.value = 2;
    last.value = undefined;
    code.value = 0;
    name.value = 1;
  } catch {
    if (attempt === loadAttempt)
      error.value = "工作簿读取失败，请选取不超过 32 MiB 的 Excel 文件。";
  } finally {
    if (attempt === loadAttempt) reading.value = false;
  }
}
function append() {
  const file = volumes.value[volumeIndex.value];
  const start = first.value;
  const end = last.value ?? (bounds.value?.e.r ?? -1) + 1;
  if (
    !file ||
    !bounds.value ||
    code.value === name.value ||
    !start ||
    start > end ||
    end > bounds.value.e.r + 1 ||
    !columns.value[code.value] ||
    !columns.value[name.value]
  ) {
    error.value = "请选择不同的编码列和名称列，并核对工作表起止行。";
    return;
  }
  const ranges = imported.get(file) ?? [];
  if (
    ranges.some((range) => range.sheet === sheet.value && range.start <= end && start <= range.end)
  ) {
    error.value = "该分卷的工作表区间与已追加内容重叠。请调整行号，或在编辑表格中修改已追加的行。";
    return;
  }
  if (end - start >= 50000) {
    error.value = "单次最多扫描 50000 行，请缩小起止行范围。";
    return;
  }
  const values: Entry[] = [];
  for (let index = start - 1; index < end; index++) {
    const entryCode = cellText(index, code.value);
    const title = cellText(index, name.value);
    if (entryCode || title) values.push({ code: entryCode, title, status: "active" });
  }
  if (!values.length || rows.value.length + values.length > 50000) {
    error.value = "所选范围为空或超过单版本 50000 项上限，未导入任何行。";
    return;
  }
  rows.value = rows.value.concat(values);
  imported.set(file, [...ranges, { sheet: sheet.value, start, end }]);
  importedCount.value++;
  error.value = "";
  keyword.value = "";
  issues.value = false;
  page.value = 1;
}
const problems = computed(() => entryProblems(rows.value));
const filtered = computed(() =>
  rows.value
    .map((row, i) => ({ row, i }))
    .filter(
      ({ row, i }) =>
        (!issues.value || problems.value.has(i)) &&
        [row.code, row.title].some((v) => v.includes(keyword.value))
    )
);
function applyStatus() {
  if (!keyword.value || issues.value) return;
  for (const { row } of filtered.value) row.status = batchStatus.value;
}
function add() {
  keyword.value = "";
  issues.value = false;
  rows.value.push({ code: "", title: "", status: "active" });
  page.value = Math.ceil(rows.value.length / 10);
}
</script>
<style scoped>
.line {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
  margin: 14px 0;
}
.line .el-input,
.line .el-select {
  width: 165px;
}
.problem {
  color: var(--el-color-danger);
}
article {
  border-top: 1px solid var(--el-border-color);
  padding-top: 12px;
}
</style>
