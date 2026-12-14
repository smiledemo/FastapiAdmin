<template>
  <section>
    <ElButton :loading="loading" @click="load">
      {{ selectable ? "选择护理或产科测试口径" : "查看十项测试结果" }}
    </ElButton>
    <p v-if="failed" role="alert">测试口径加载失败，请检查异常明细权限后重试。</p>
    <template v-if="items.length">
      <p>
        山东省标 2026 · 测试口径，未经业务审核。合成样本含 10 条一般护理记录、6
        次单胎分娩。结果为百分数。
      </p>
      <p v-if="selectable">
        套用将替换下方表单。院端暂用与省标相同的字段和编码，请按实际接口修改医院侧条件。先确认批次已按统计期间和粒度去重。
      </p>
      <ElTable :data="items">
        <ElTableColumn label="指标" min-width="185">
          <template #default="{ row }">{{ row.definition.name }}<br />{{ row.code }}</template>
        </ElTableColumn>
        <ElTableColumn label="分子 / 分母" prop="description" min-width="205" />
        <ElTableColumn label="样本计算" min-width="150">
          <template #default="{ row }"
            >{{ row.preview.numerator }} / {{ row.preview.denominator }} =
            {{ row.preview.value }}%</template
          >
        </ElTableColumn>
        <ElTableColumn v-if="selectable" width="82">
          <template #default="{ row }"
            ><ElButton link type="primary" @click="emit('select', row.definition)"
              >套用</ElButton
            ></template
          >
        </ElTableColumn>
      </ElTable>
    </template>
  </section>
</template>

<script setup lang="ts">
import type { Definition } from "./metric-definition";
import { ref } from "vue";
import { api } from "../archive/intake";
defineProps<{ selectable?: boolean }>();
const emit = defineEmits<{ select: [definition: Definition] }>();
type Example = {
  code: string;
  description: string;
  definition: Definition;
  preview: { numerator: string; denominator: string; value: string };
};
const loading = ref(false);
const failed = ref(false);
const items = ref<Example[]>([]);
async function load() {
  loading.value = true;
  failed.value = false;
  try {
    items.value = (
      await api<{ items: Example[] }>("/integration/standard-warehouse/metric-examples")
    ).items;
  } catch {
    failed.value = true;
  } finally {
    loading.value = false;
  }
}
</script>
