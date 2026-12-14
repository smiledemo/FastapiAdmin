<template>
  <div class="art-page">
    <ElCard v-loading="loading">
      <template #header><strong>医院工作台</strong></template>
      <div v-if="returnTab && tab !== returnTab" class="return-link">
        <ElButton link type="primary" @click="returnToModule"
          >返回{{ moduleLabels[returnTab] }}</ElButton
        >
      </div>
      <ElTabs v-model="tab">
        <ElTabPane label="工作台" name="home">
          <section class="portal-section">
            <div class="portal-heading">
              <h2>业务入口</h2>
              <ElButton link @click="loadModules">刷新权限</ElButton>
            </div>
            <p v-if="moduleLoadFailed" role="alert">业务入口加载失败，请刷新权限后重试。</p>
            <p v-else-if="!loading && !businessEntries.length">当前账号暂无可用业务入口。</p>
            <div class="portal-grid">
              <ElButton v-for="entry in businessEntries" :key="entry" @click="tab = entry">
                {{ moduleLabels[entry] }}
              </ElButton>
              <ElButton v-if="modules.scan" @click="openMobileScan">手机扫描</ElButton>
            </div>
          </section>
          <section class="portal-section">
            <h2>待办与通知</h2>
            <div class="portal-grid">
              <ElButton v-for="entry in workEntries" :key="entry.label" @click="entry.open">
                {{ entry.label }}
              </ElButton>
              <ElButton @click="tab = 'grantRequests'">授权申请</ElButton>
              <ElButton v-if="rolloutVisible" @click="tab = 'rollout'">推广与运维移交</ElButton>
            </div>
          </section>
        </ElTabPane>
        <ElTabPane v-if="rolloutVisible" lazy label="推广与移交" name="rollout">
          <RolloutWorkspace :manage="capabilities.manage" />
        </ElTabPane>
        <ElTabPane v-if="modules.standardLibrary" lazy label="省标版本管理" name="standardLibrary">
          <StandardLibrary
            :inventory="!!modules.inventory"
            :edit="!!modules.standardEdit"
            :review="!!modules.releaseReview"
          />
        </ElTabPane>
        <ElTabPane v-if="modules.inventory" lazy label="数据接入摸底" name="inventory">
          <IntegrationInventory />
        </ElTabPane>
        <ElTabPane v-if="modules.collection" lazy label="采集与水位" name="collection">
          <CollectionWorkspace :quality="!!modules.quality" @inspect="inspectBatch" />
        </ElTabPane>
        <ElTabPane v-if="modules.quality" lazy label="数据质控" name="quality">
          <QualityWorkspace
            :target="qualityTarget"
            :run="!!modules.qualityRun"
            :manage="!!modules.qualityRules"
            :findings="!!modules.qualityFindings"
          />
        </ElTabPane>
        <ElTabPane
          v-if="modules.standardEffective"
          lazy
          label="省标生效选择"
          name="standardEffective"
        >
          <StandardEffective />
        </ElTabPane>
        <ElTabPane
          v-if="modules.standardWarehouse"
          lazy
          label="省标中间库"
          name="standardWarehouse"
        >
          <StandardWarehouse />
        </ElTabPane>
        <ElTabPane
          v-if="modules.standardSubmissions"
          lazy
          label="省标报送与反馈"
          name="standardSubmissions"
        >
          <StandardSubmissions />
        </ElTabPane>
        <ElTabPane
          v-if="modules.standardRemediation"
          lazy
          label="院省整改复核"
          name="standardRemediation"
        >
          <StandardRemediation />
        </ElTabPane>
        <ElTabPane
          v-if="modules.readAuthorization"
          lazy
          label="采集只读授权"
          name="readAuthorization"
        >
          <IntegrationReadAuthorization />
        </ElTabPane>
        <ElTabPane v-if="capabilities.manage" label="组织" name="organisation">
          <div class="actions">
            <ElButton @click="open('campus')">新增院区</ElButton>
            <ElButton @click="open('department')">新增科室</ElButton>
            <ElButton @click="open('unit')">新增业务单元</ElButton>
          </div>
          <h3>院区</h3>
          <ElTable :data="overview.campuses">
            <ElTableColumn prop="code" label="编码" />
            <ElTableColumn prop="name" label="院区" />
          </ElTable>
          <h3>行政组织</h3>
          <ElTable :data="overview.departments">
            <ElTableColumn prop="code" label="编码" />
            <ElTableColumn prop="name" label="部门" />
            <ElTableColumn label="类型">
              <template #default="{ row }">{{ departmentKinds[row.kind] || row.kind }}</template>
            </ElTableColumn>
            <ElTableColumn label="上级">
              <template #default="{ row }">{{ deptName(row.parent_id) }}</template>
            </ElTableColumn>
            <ElTableColumn label="操作" width="90">
              <template #default="{ row }">
                <ElButton link type="primary" @click="editDepartment(row)">编辑</ElButton>
              </template>
            </ElTableColumn>
          </ElTable>
          <h3>业务单元及协作组织</h3>
          <ElTable :data="overview.units">
            <ElTableColumn prop="name" label="名称" />
            <ElTableColumn label="类型">
              <template #default="{ row }">{{ unitKinds[row.kind] || row.kind }}</template>
            </ElTableColumn>
            <ElTableColumn label="关联组织">
              <template #default="{ row }">{{
                row.department_ids.map(deptName).join("、")
              }}</template>
            </ElTableColumn>
          </ElTable>
        </ElTabPane>
        <ElTabPane v-if="capabilities.manage" label="任职与授权" name="people">
          <div class="actions">
            <ElInput
              v-model="keyword"
              placeholder="搜索姓名或登录账号"
              @keyup.enter="searchPeople(0)"
            />
            <ElButton @click="searchPeople(0)">搜索</ElButton>
            <ElButton :disabled="peopleOffset === 0" @click="searchPeople(peopleOffset - 30)"
              >上一页</ElButton
            >
            <ElButton :disabled="people.length < 30" @click="searchPeople(peopleOffset + 30)"
              >下一页</ElButton
            >
          </div>
          <ElSelect v-model="personId" placeholder="选择人员" filterable @change="loadPerson">
            <ElOption
              v-for="person in people"
              :key="person.id"
              :label="person.name + '（' + person.username + '）'"
              :value="person.id"
            />
          </ElSelect>
          <template v-if="personId">
            <div class="actions">
              <ElButton type="primary" @click="open('appointment')">新增任职</ElButton>
              <ElButton @click="open('grant')">新增授权</ElButton>
            </div>
            <h3>任职记录</h3>
            <ElTable :data="appointments">
              <ElTableColumn prop="post" label="岗位" />
              <ElTableColumn label="科室">
                <template #default="{ row }">{{ deptName(row.dept_id) }}</template>
              </ElTableColumn>
              <ElTableColumn label="有效期" min-width="230">
                <template #default="{ row }">{{ period(row) }}</template>
              </ElTableColumn>
              <ElTableColumn label="操作" width="110">
                <template #default="{ row }">
                  <ElButton
                    v-if="!row.revoked_at"
                    link
                    type="danger"
                    @click="revoke('appointments', row.id)"
                    >结束任职</ElButton
                  >
                </template>
              </ElTableColumn>
            </ElTable>
            <h3>授权记录</h3>
            <ElTable :data="grants">
              <ElTableColumn label="角色">
                <template #default="{ row }">{{ roleName(row.role_id) }}</template>
              </ElTableColumn>
              <ElTableColumn label="限定操作">
                <template #default="{ row }">{{
                  grantOperations[row.action] || "角色全部操作"
                }}</template>
              </ElTableColumn>
              <ElTableColumn label="范围">
                <template #default="{ row }">{{ scopeName(row) }}</template>
              </ElTableColumn>
              <ElTableColumn label="效果">
                <template #default="{ row }">{{
                  row.effect === "allow" ? "允许" : "禁止"
                }}</template>
              </ElTableColumn>
              <ElTableColumn label="有效期" min-width="230">
                <template #default="{ row }">{{ period(row) }}</template>
              </ElTableColumn>
              <ElTableColumn label="操作" width="90">
                <template #default="{ row }">
                  <ElButton
                    v-if="!row.revoked_at && !protectedRole(row.role_id)"
                    link
                    type="danger"
                    @click="revoke('grants', row.id)"
                    >撤销</ElButton
                  >
                </template>
              </ElTableColumn>
            </ElTable>
          </template>
        </ElTabPane>
        <ElTabPane v-if="capabilities.manage" label="角色目录" name="roles">
          <ElTable :data="overview.roles">
            <ElTableColumn prop="name" label="角色" />
            <ElTableColumn prop="code" label="编码" />
            <ElTableColumn label="操作权限" min-width="230">
              <template #default="{ row }">{{ row.actions.join("、") }}</template>
            </ElTableColumn>
          </ElTable>
        </ElTabPane>
        <ElTabPane v-if="capabilities.audit" label="审计" name="audit">
          <ElForm label-position="top" class="hospital-audit-filters" @submit.prevent="searchAudit">
            <ElFormItem label="操作编码">
              <ElInput v-model="auditFilters.action" clearable maxlength="64" />
            </ElFormItem>
            <ElFormItem label="操作者编号">
              <ElInputNumber
                v-model="auditFilters.actor_id"
                :min="1"
                :precision="0"
                :controls="false"
              />
            </ElFormItem>
            <ElFormItem label="对象编号">
              <ElInputNumber
                v-model="auditFilters.target_id"
                :min="1"
                :precision="0"
                :controls="false"
              />
            </ElFormItem>
            <ElFormItem label="起始时间">
              <ElDatePicker v-model="auditFilters.from_at" type="datetime" />
            </ElFormItem>
            <ElFormItem label="结束时间">
              <ElDatePicker v-model="auditFilters.until_at" type="datetime" />
            </ElFormItem>
            <ElButton type="primary" native-type="submit" :loading="auditLoading">查询</ElButton>
          </ElForm>
          <p v-if="auditFailed" role="alert">{{ auditFailed }}</p>
          <div class="actions">
            <ElButton
              :disabled="auditLoading || auditCursors.length < 2"
              @click="loadAudit(auditCursors.slice(0, -1))"
              >上一页</ElButton
            >
            <ElButton
              :disabled="auditLoading || auditNext === null"
              @click="loadAudit([...auditCursors, auditNext])"
              >下一页</ElButton
            >
          </div>
          <ElTable
            v-loading="auditLoading"
            :data="audit"
            row-key="id"
            empty-text="没有符合条件的审计记录"
          >
            <ElTableColumn type="expand" label="详情" width="64">
              <template #default="{ row }">
                <EvidenceView :data="row.details" :labels="auditLabels" />
              </template>
            </ElTableColumn>
            <ElTableColumn prop="id" label="记录编号" width="96" />
            <ElTableColumn label="操作时间" min-width="160">
              <template #default="{ row }">{{ formatTime(row.occurred_at) }}</template>
            </ElTableColumn>
            <ElTableColumn prop="action" label="操作" />
            <ElTableColumn prop="actor_id" label="操作者编号" />
            <ElTableColumn prop="target_id" label="对象编号" />
          </ElTable>
        </ElTabPane>
        <ElTabPane v-if="modules.archive" label="可访问档案" name="resources">
          <div class="actions">
            <ElButton :disabled="resourceOffset === 0" @click="loadResources(resourceOffset - 50)"
              >上一页</ElButton
            >
            <ElButton :disabled="resources.length < 50" @click="loadResources(resourceOffset + 50)"
              >下一页</ElButton
            >
          </div>
          <ElTable :data="resources" empty-text="当前授权下没有可访问的档案">
            <ElTableColumn prop="name" label="档案名称" />
            <ElTableColumn label="密级">
              <template #default="{ row }">{{ classifications[row.classification] }}</template>
            </ElTableColumn>
            <ElTableColumn label="操作" min-width="200">
              <template #default="{ row }">
                <ElButton
                  v-if="row.version_id"
                  link
                  type="primary"
                  @click="openArchiveVersion(row.version_id)"
                  >打开档案</ElButton
                >
                <ElButton
                  v-if="row.state === 'published' || row.state === 'frozen'"
                  link
                  type="primary"
                  @click="requestGrant(row)"
                  >申请操作授权</ElButton
                >
              </template>
            </ElTableColumn>
          </ElTable>
        </ElTabPane>
        <ElTabPane
          :label="capabilities.manage ? '授权申请处理' : '我的授权申请'"
          name="grantRequests"
        >
          <div class="actions">
            <ElButton @click="loadGrantRequests(requestOffset)">刷新</ElButton>
            <ElButton :disabled="requestOffset === 0" @click="loadGrantRequests(requestOffset - 50)"
              >上一页</ElButton
            >
            <ElButton
              :disabled="grantRequests.length < 50"
              @click="loadGrantRequests(requestOffset + 50)"
              >下一页</ElButton
            >
          </div>
          <ElTable :data="grantRequests" empty-text="暂无授权申请">
            <ElTableColumn
              v-if="capabilities.manage"
              prop="user_id"
              label="申请人编号"
              width="105"
            />
            <ElTableColumn prop="resource_id" label="档案版本资源编号" width="135" />
            <ElTableColumn label="申请操作" width="105">
              <template #default="{ row }">{{ grantOperations[row.action] }}</template>
            </ElTableColumn>
            <ElTableColumn prop="reason" label="申请原因" min-width="160" />
            <ElTableColumn label="授权截止" min-width="155">
              <template #default="{ row }">{{ formatTime(row.ends_at) }}</template>
            </ElTableColumn>
            <ElTableColumn label="申请状态" width="100">
              <template #default="{ row }">{{ requestStatuses[row.status] }}</template>
            </ElTableColumn>
            <ElTableColumn prop="decision_reason" label="处理说明" min-width="150" />
            <ElTableColumn v-if="capabilities.manage" label="处理" width="130">
              <template #default="{ row }">
                <template v-if="row.status === 'pending'">
                  <ElButton
                    link
                    type="primary"
                    :disabled="deciding"
                    @click="decideRequest(row.id, 'approve')"
                    >批准</ElButton
                  >
                  <ElButton
                    link
                    type="danger"
                    :disabled="deciding"
                    @click="decideRequest(row.id, 'reject')"
                    >拒绝</ElButton
                  >
                </template>
              </template>
            </ElTableColumn>
          </ElTable>
        </ElTabPane>
        <ElTabPane
          v-if="canShowTab('archive')"
          :label="modules.archive ? '档案采集' : '档案消息'"
          name="archive"
          lazy
        >
          <ArchiveIntake
            :selected-version="archiveTarget"
            :scan-target="scanTarget"
            :work-target="archiveWorkTarget"
          />
        </ElTabPane>
        <ElTabPane v-if="modules.knowledge" label="知识库与广场" name="knowledge" lazy>
          <KnowledgeWorkspace :prefer-accreditation="!modules.inspection" />
        </ElTabPane>
        <ElTabPane
          v-if="canShowTab('inspection')"
          :label="modules.inspection ? '大型医院巡查' : '巡查催办'"
          name="inspection"
          lazy
        >
          <AssessmentWorkspace
            business-type="LARGE_HOSPITAL_INSPECTION"
            :portal-target="inspectionTarget"
            :notice-target="inspectionNotice"
          />
        </ElTabPane>
        <ElTabPane
          v-if="canShowTab('accreditation')"
          :label="modules.accreditation ? '三级医院等级评审' : '评审催办'"
          name="accreditation"
          lazy
        >
          <AssessmentWorkspace
            business-type="TERTIARY_HOSPITAL_ACCREDITATION"
            :portal-target="accreditationTarget"
            :notice-target="accreditationNotice"
          />
        </ElTabPane>
        <ElTabPane
          v-if="canShowTab('meetings')"
          :label="modules.meetings ? '会议与现场记录' : '会议通知'"
          name="meetings"
          lazy
        >
          <MeetingWorkspace :notice-target="meetingNotice" @archive="openArchiveVersion" />
        </ElTabPane>
        <ElTabPane
          v-if="modules.meetings || modules.archive"
          label="移动现场协同"
          name="mobile-field"
          lazy
        >
          <MobileField
            :can-scan="!!modules.scan"
            @archive="openArchiveVersion"
            @scan="openMobileScan"
          />
        </ElTabPane>
        <ElTabPane v-if="modules.metrics" label="指标中心" name="metrics" lazy>
          <MetricWorkspace />
        </ElTabPane>
        <ElTabPane v-if="modules.reports" label="统计报告" name="reports" lazy>
          <ReportWorkspace @archive="openArchiveVersion" />
        </ElTabPane>
      </ElTabs>
    </ElCard>

    <ElDialog
      v-model="metricSourceOpen"
      title="正式指标运行"
      width="min(94vw, 790px)"
      destroy-on-close
    >
      <MetricAnalysis
        v-if="metricSourceOpen && metricTarget"
        :key="metricTarget.run_id"
        :definition-id="metricTarget.definition_id"
        :initial-run-id="metricTarget.run_id"
      />
    </ElDialog>

    <ElDialog
      v-model="dialog"
      :title="editingDepartment ? '编辑组织' : formTitle[mode]"
      width="520px"
      :close-on-click-modal="false"
    >
      <ElForm label-width="100px" @submit.prevent="save">
        <template v-if="['campus', 'department', 'unit'].includes(mode)">
          <ElFormItem v-if="!editingDepartment" label="编码"
            ><ElInput v-model.trim="form.code" maxlength="48"
          /></ElFormItem>
          <ElFormItem label="名称"><ElInput v-model.trim="form.name" maxlength="64" /></ElFormItem>
        </template>
        <ElFormItem v-if="mode === 'department' && !editingDepartment" label="组织类型">
          <ElSelect v-model="form.kind"
            ><ElOption
              v-for="(label, key) in departmentKinds"
              :key="key"
              :label="label"
              :value="key"
          /></ElSelect>
        </ElFormItem>
        <ElFormItem v-if="mode === 'unit'" label="单元类型">
          <ElSelect v-model="form.kind"
            ><ElOption v-for="(label, key) in unitKinds" :key="key" :label="label" :value="key"
          /></ElSelect>
        </ElFormItem>
        <ElFormItem v-if="mode === 'department' && form.kind !== 'hospital'" label="上级组织">
          <ElSelect v-model="form.parent_id" clearable>
            <ElOption
              v-for="dept in overview.departments.filter((item) => item.id !== editingDepartment)"
              :key="dept.id"
              :label="dept.name"
              :value="dept.id"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem v-if="mode === 'unit'" label="关联组织">
          <ElSelect v-model="form.department_ids" multiple filterable>
            <ElOption
              v-for="dept in overview.departments"
              :key="dept.id"
              :label="dept.name"
              :value="dept.id"
            />
          </ElSelect>
        </ElFormItem>
        <ElFormItem v-if="mode === 'unit' || mode === 'appointment'" label="院区">
          <ElSelect v-model="form.campus_id" clearable>
            <ElOption
              v-for="campus in overview.campuses"
              :key="campus.id"
              :label="campus.name"
              :value="campus.id"
            />
          </ElSelect>
        </ElFormItem>
        <template v-if="mode === 'appointment'">
          <ElFormItem label="任职科室">
            <ElSelect v-model="form.dept_id" filterable>
              <ElOption
                v-for="dept in overview.departments"
                :key="dept.id"
                :label="dept.name"
                :value="dept.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="岗位"><ElInput v-model.trim="form.post" maxlength="64" /></ElFormItem>
          <ElFormItem label="主职"><ElSwitch v-model="form.is_primary" /></ElFormItem>
        </template>
        <template v-if="mode === 'grant'">
          <ElFormItem label="角色">
            <ElSelect v-model="form.role_id" filterable>
              <ElOption
                v-for="role in assignableRoles"
                :key="role.id"
                :label="role.name"
                :value="role.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="绑定任职">
            <ElSelect v-model="form.appointment_id" clearable placeholder="可选">
              <ElOption
                v-for="item in currentAppointments"
                :key="item.id"
                :label="deptName(item.dept_id) + ' · ' + item.post"
                :value="item.id"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="范围">
            <ElSelect v-model="form.scope" @change="form.scope_id = undefined">
              <ElOption v-for="(label, key) in scopes" :key="key" :label="label" :value="key" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem
            v-if="form.scope === 'department' || form.scope === 'campus'"
            label="范围对象"
          >
            <ElSelect v-model="form.scope_id" filterable>
              <ElOption
                v-for="item in form.scope === 'campus' ? overview.campuses : overview.departments"
                :key="item.id"
                :value="item.id"
                :label="item.name"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem v-if="form.scope === 'resource'" label="资源编号">
            <ElInputNumber v-model="form.scope_id" :min="1" />
          </ElFormItem>
          <ElFormItem label="权限效果">
            <ElSelect v-model="form.effect">
              <ElOption label="允许" value="allow" /><ElOption label="显式禁止" value="deny" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem v-if="form.effect === 'allow'" label="最高密级">
            <ElSelect v-model="form.max_classification">
              <ElOption
                v-for="(label, index) in classifications"
                :key="index"
                :label="label"
                :value="index"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="授权原因"
            ><ElInput v-model.trim="form.reason" maxlength="250"
          /></ElFormItem>
        </template>
        <template v-if="mode === 'grantRequest'">
          <ElFormItem label="档案版本">{{ form.name }}（#{{ form.resource_id }}）</ElFormItem>
          <ElFormItem label="申请操作">
            <ElSelect v-model="form.action">
              <ElOption
                v-for="(label, action) in grantOperations"
                :key="action"
                :label="label"
                :value="action"
              />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="申请原因">
            <ElInput v-model.trim="form.reason" type="textarea" maxlength="250" />
          </ElFormItem>
        </template>
        <template v-if="mode === 'grant' || mode === 'appointment' || mode === 'grantRequest'">
          <ElFormItem v-if="mode !== 'grantRequest'" label="生效时间"
            ><ElDatePicker v-model="form.starts_at" type="datetime" placeholder="默认立即生效"
          /></ElFormItem>
          <ElFormItem label="失效时间"
            ><ElDatePicker
              v-model="form.ends_at"
              type="datetime"
              :placeholder="mode === 'grantRequest' ? '请选择截止时间' : '按需设置'"
          /></ElFormItem>
        </template>
      </ElForm>
      <template #footer>
        <ElButton @click="dialog = false">取消</ElButton>
        <ElButton
          type="primary"
          :loading="saving"
          :disabled="mode === 'grantRequest' && (!form.reason || !form.ends_at)"
          @click="save"
          >保存</ElButton
        >
      </template>
    </ElDialog>
  </div>
</template>

<script setup lang="ts">
import EvidenceView from "../integration/evidence-view.vue";
import { computed, defineAsyncComponent, onMounted, provide, reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { request } from "@utils";
import { api } from "../archive/intake";
import { portalLinks, type AssessmentTarget, type RunSource } from "../portal-links";

defineOptions({ name: "HospitalFoundation" });
const AssessmentWorkspace = defineAsyncComponent(() => import("../assessment/index.vue"));
const KnowledgeWorkspace = defineAsyncComponent(
  () => import("../assessment/knowledge-workspace.vue")
);
const MetricAnalysis = defineAsyncComponent(() => import("../metric/analysis.vue"));
const MeetingWorkspace = defineAsyncComponent(() => import("../meeting/index.vue"));
const ReportWorkspace = defineAsyncComponent(() => import("../report/index.vue"));
const MetricWorkspace = defineAsyncComponent(() => import("../metric/index.vue"));
const MobileField = defineAsyncComponent(() => import("../meeting/mobile.vue"));
const ArchiveIntake = defineAsyncComponent(() => import("../archive/index.vue"));
const RolloutWorkspace = defineAsyncComponent(() => import("../rollout/index.vue"));
const CollectionWorkspace = defineAsyncComponent(() => import("../integration/collection.vue"));
const QualityWorkspace = defineAsyncComponent(() => import("../integration/quality.vue"));
const qualityTarget = ref<{ stream: number; batch: number }>();
function inspectBatch(stream: number, batch: number) {
  qualityTarget.value = { stream, batch };
  tab.value = "quality";
}
const StandardLibrary = defineAsyncComponent(() => import("../integration/standard-library.vue"));
const IntegrationInventory = defineAsyncComponent(() => import("../integration/index.vue"));
const StandardEffective = defineAsyncComponent(
  () => import("../integration/standard-effective.vue")
);
const StandardWarehouse = defineAsyncComponent(
  () => import("../integration/standard-warehouse.vue")
);
const StandardSubmissions = defineAsyncComponent(
  () => import("../integration/standard-submissions.vue")
);
const StandardRemediation = defineAsyncComponent(
  () => import("../integration/standard-remediation.vue")
);
const IntegrationReadAuthorization = defineAsyncComponent(
  () => import("../integration/read-authorization.vue")
);
const rolloutVisible = ref(false);

const base = "/hospital/foundation";
type Named = { id: number; code: string; name: string };
type Role = Named & { actions: string[] };
type Overview = {
  campuses: Named[];
  departments: Array<Named & { kind: string; parent_id: number | null }>;
  units: Array<Named & { kind: string; department_ids: number[] }>;
  roles: Role[];
};
type Period = { starts_at: string; ends_at: string | null; revoked_at: string | null };
type Appointment = Period & { id: number; dept_id: number; post: string };
type Grant = Period & {
  id: number;
  role_id: number;
  action: GrantOperation | null;
  scope: string;
  scope_id: number | null;
  effect: string;
};
type GrantOperation = "archive:download" | "archive:print";
type GrantRequest = {
  id: number;
  user_id: number;
  resource_id: number;
  action: GrantOperation;
  reason: string;
  status: "pending" | "approved" | "rejected" | "expired" | "invalidated";
  ends_at: string;
  decision_reason: string | null;
};
type Mode = "campus" | "department" | "unit" | "appointment" | "grant" | "grantRequest";
type Form = {
  code?: string;
  name?: string;
  kind?: string;
  parent_id?: number;
  campus_id?: number;
  department_ids?: number[];
  dept_id?: number;
  post?: string;
  is_primary?: boolean;
  role_id?: number;
  appointment_id?: number;
  scope?: string;
  scope_id?: number;
  effect?: string;
  max_classification?: number;
  reason?: string;
  action?: GrantOperation;
  resource_id?: number;
  starts_at?: Date;
  ends_at?: Date;
};

const departmentKinds: Record<string, string> = {
  hospital: "医院",
  administration: "职能",
  clinical: "临床",
  technical: "医技",
  nursing: "护理",
};
const unitKinds: Record<string, string> = {
  ward: "病区",
  outpatient: "门诊",
  center: "专业中心",
  committee: "委员会",
};
const scopes: Record<string, string> = {
  hospital: "全院",
  campus: "院区",
  department: "科室",
  resource: "指定资源",
};
const classifications = ["普通", "内部", "高敏感"];
const grantOperations: Record<string, string> = {
  "archive:download": "下载",
  "archive:print": "打印",
};
const requestStatuses: Record<string, string> = {
  pending: "待处理",
  approved: "已批准",
  rejected: "已拒绝",
  expired: "已过期",
  invalidated: "因档案作废终止",
};
const formTitle = {
  campus: "新增院区",
  department: "新增科室",
  unit: "新增业务单元",
  appointment: "新增任职",
  grant: "新增授权",
  grantRequest: "申请操作授权",
};
const endpoints = {
  campus: "campuses",
  department: "departments",
  unit: "units",
  appointment: "appointments",
  grant: "grants",
  grantRequest: "grant-requests",
};

const capabilities = ref({ manage: false, audit: false });
const overview = ref<Overview>({ campuses: [], departments: [], units: [], roles: [] });
const loading = ref(true);
const saving = ref(false);
const tab = ref("home");
const returnTab = ref<string>();
const moduleLabels: Record<string, string> = {
  home: "工作台",
  resources: "可访问档案",
  archive: "档案",
  knowledge: "知识库与广场",
  inspection: "大型医院巡查",
  accreditation: "三级医院等级评审",
  meetings: "会议与现场记录",
  "mobile-field": "移动现场协同",
  metrics: "指标中心",
  reports: "统计报告",
  inventory: "数据接入摸底",
  standardLibrary: "省标版本管理",
  collection: "采集与水位",
  quality: "数据质控",
  standardEffective: "省标生效选择",
  standardWarehouse: "省标中间库",
  standardSubmissions: "省标报送与反馈",
  standardRemediation: "院省整改复核",
  readAuthorization: "采集只读授权",
};
type PortalModule =
  | "archive"
  | "knowledge"
  | "inspection"
  | "accreditation"
  | "meetings"
  | "metrics"
  | "reports"
  | "collection"
  | "quality"
  | "standardLibrary"
  | "inventory"
  | "standardEffective"
  | "standardWarehouse"
  | "standardSubmissions"
  | "standardRemediation"
  | "readAuthorization";
const moduleOrder: PortalModule[] = [
  "archive",
  "knowledge",
  "inspection",
  "accreditation",
  "meetings",
  "metrics",
  "reports",
  "inventory",
  "standardLibrary",
  "collection",
  "quality",
  "standardEffective",
  "standardWarehouse",
  "standardSubmissions",
  "standardRemediation",
  "readAuthorization",
];
type InboxModule = "archive" | "inspection" | "accreditation" | "meetings";
type ModuleFlags = Record<
  | PortalModule
  | "standardEdit"
  | "releaseReview"
  | "qualityRules"
  | "qualityRun"
  | "qualityFindings"
  | "scan"
  | `${InboxModule}_inbox`,
  boolean
>;
const modules = ref<Partial<ModuleFlags>>({});
const moduleLoadFailed = ref(false);
const businessEntries = computed(() => moduleOrder.filter((name) => modules.value[name]));
function canShowTab(name: PortalModule) {
  return !!(modules.value[name] || modules.value[`${name as InboxModule}_inbox`]);
}
const archiveTarget = ref<{ id: number }>();
const scanTarget = ref(0);
const archiveWorkTarget = ref(0);
const inspectionNotice = ref(0);
const accreditationNotice = ref(0);
const meetingNotice = ref<{ kind: "decision" | "schedule" }>();
const inspectionTarget = ref<AssessmentTarget>();
const accreditationTarget = ref<AssessmentTarget>();
const metricTarget = ref<RunSource>();
const metricSourceOpen = ref(false);
const workEntries = computed(() => [
  ...(canShowTab("archive")
    ? [
        {
          label: "档案任务与消息",
          open: () => {
            archiveWorkTarget.value++;
            tab.value = "archive";
          },
        },
      ]
    : []),
  ...(canShowTab("inspection")
    ? [
        {
          label: "巡查催办",
          open: () => {
            inspectionNotice.value++;
            tab.value = "inspection";
          },
        },
      ]
    : []),
  ...(canShowTab("accreditation")
    ? [
        {
          label: "评审催办",
          open: () => {
            accreditationNotice.value++;
            tab.value = "accreditation";
          },
        },
      ]
    : []),
  ...(canShowTab("meetings")
    ? [
        {
          label: "会议决议通知",
          open: () => {
            meetingNotice.value = { kind: "decision" };
            tab.value = "meetings";
          },
        },
        {
          label: "现场排程通知",
          open: () => {
            meetingNotice.value = { kind: "schedule" };
            tab.value = "meetings";
          },
        },
      ]
    : []),
]);
async function navigateSource(destination: PortalModule) {
  if (!modules.value[destination]) await loadModules();
  if (!modules.value[destination]) {
    ElMessage.warning("当前账号无法打开该来源，请核对权限。");
    return false;
  }
  if (tab.value !== destination) {
    if (moduleLabels[tab.value]) returnTab.value = tab.value;
    tab.value = destination;
  }
  return true;
}
function returnToModule() {
  if (returnTab.value) tab.value = returnTab.value;
  returnTab.value = undefined;
}
function openMobileScan() {
  void navigateSource("archive").then((opened) => {
    if (opened) scanTarget.value++;
  });
}
function openArchiveVersion(id: number) {
  void navigateSource("archive").then((opened) => {
    if (opened) archiveTarget.value = { id };
  });
}
function openAssessment(target: AssessmentTarget) {
  const inspection = target.businessType === "LARGE_HOSPITAL_INSPECTION";
  void navigateSource(inspection ? "inspection" : "accreditation").then((opened) => {
    if (opened) (inspection ? inspectionTarget : accreditationTarget).value = { ...target };
  });
}
function openMetric(run: RunSource) {
  void navigateSource("metrics").then((opened) => {
    if (!opened) return;
    metricTarget.value = run;
    metricSourceOpen.value = true;
  });
}
provide(portalLinks, {
  active: tab,
  archive: openArchiveVersion,
  assessment: openAssessment,
  metric: openMetric,
});

async function loadModules() {
  moduleLoadFailed.value = false;
  try {
    modules.value = await api<ModuleFlags>("/portal/modules");
    if (
      tab.value !== "home" &&
      moduleOrder.includes(tab.value as PortalModule) &&
      !canShowTab(tab.value as PortalModule)
    ) {
      tab.value = "home";
    }
  } catch {
    moduleLoadFailed.value = true;
  }
}
const mode = ref<Mode>("campus");
const editingDepartment = ref<number>();
const dialog = ref(false);
const form = ref<Form>({});
const keyword = ref("");
const people = ref<Array<{ id: number; name: string; username: string }>>([]);
const personId = ref<number>();
const appointments = ref<Appointment[]>([]);
const grants = ref<Grant[]>([]);
const audit = ref<Array<Record<string, unknown>>>([]);
const resources = ref<
  Array<{
    id: number;
    name: string;
    classification: number;
    state: string;
    version_id: number | null;
  }>
>([]);
const grantRequests = ref<GrantRequest[]>([]);
const deciding = ref(false);
const peopleOffset = ref(0);
const auditCursors = ref<(number | null)[]>([null]);
const auditNext = ref<number | null>(null);
const auditLabels = {
  before: "变更前",
  after: "变更后",
  reason: "原因",
  operation: "操作",
  result: "结果",
  user_id: "用户编号",
  dept_id: "科室编号",
  resource_id: "档案编号",
  returned_count: "返回记录数",
};
type AuditPage = { items: Array<Record<string, unknown>>; next_before_id: number | null };
const auditLoading = ref(false);
const auditFailed = ref("");
const auditFilters = reactive<{
  action: string;
  actor_id?: number;
  target_id?: number;
  from_at?: Date;
  until_at?: Date;
}>({ action: "" });
let appliedAuditFilters: Record<string, unknown> = {};
const resourceOffset = ref(0);
const requestOffset = ref(0);

function protectedRole(id: number) {
  return overview.value.roles
    .find((role) => role.id === id)
    ?.actions.some((action) => action.startsWith("foundation:"));
}
const assignableRoles = computed(() =>
  overview.value.roles.filter((role) => !protectedRole(role.id))
);
const currentAppointments = computed(() =>
  appointments.value.filter(
    (item) => !item.revoked_at && (!item.ends_at || Date.parse(item.ends_at) > Date.now())
  )
);
const deptName = (id?: number | null) =>
  overview.value.departments.find((dept) => dept.id === id)?.name || "—";
const roleName = (id: number) =>
  overview.value.roles.find((role) => role.id === id)?.name || String(id);
const formatTime = (value: string) => new Date(value).toLocaleString();
const period = (row: Period) =>
  row.revoked_at
    ? "已撤销 " + formatTime(row.revoked_at)
    : formatTime(row.starts_at) + " 至 " + (row.ends_at ? formatTime(row.ends_at) : "未设置");
function scopeName(row: Grant) {
  if (row.scope === "department") return deptName(row.scope_id);
  if (row.scope === "campus")
    return overview.value.campuses.find((item) => item.id === row.scope_id)?.name || "—";
  return row.scope === "resource" ? "资源 #" + row.scope_id : scopes[row.scope];
}

async function get<T>(path: string, params?: Record<string, unknown>): Promise<T> {
  const response = await request<ApiResponse<T>>({ url: base + path, method: "get", params });
  return response.data.data as T;
}

async function searchPeople(offset: number) {
  people.value = await get("/people", { keyword: keyword.value, offset });
  peopleOffset.value = offset;
  if (!people.value.some((person) => person.id === personId.value)) {
    personId.value = undefined;
    appointments.value = [];
    grants.value = [];
  }
}

async function loadPerson() {
  const id = personId.value;
  if (!id) return;
  const [newAppointments, newGrants] = await Promise.all([
    get<Appointment[]>(`/people/${id}/appointments`),
    get<Grant[]>(`/people/${id}/grants`),
  ]);
  if (personId.value === id) {
    appointments.value = newAppointments;
    grants.value = newGrants;
  }
}

function searchAudit() {
  if (auditLoading.value) return;
  const { from_at, until_at } = auditFilters;
  if (from_at && until_at && from_at >= until_at) {
    auditFailed.value = "结束时间须晚于起始时间。";
    return;
  }
  const filters = {
    action: auditFilters.action.trim() || undefined,
    actor_id: auditFilters.actor_id,
    target_id: auditFilters.target_id,
    from_at: auditFilters.from_at?.toISOString(),
    until_at: auditFilters.until_at?.toISOString(),
  };
  void loadAudit([null], filters);
}

async function loadAudit(cursors: (number | null)[], filters = appliedAuditFilters) {
  if (auditLoading.value) return;
  auditLoading.value = true;
  auditFailed.value = "";
  try {
    const page = await get<AuditPage>("/audit/page", {
      ...filters,
      before_id: cursors.at(-1) ?? undefined,
    });
    audit.value = page.items;
    const first = page.items[0]?.id;
    auditCursors.value =
      cursors.length === 1 && cursors[0] === null && typeof first === "number"
        ? [first + 1]
        : cursors;
    auditNext.value = page.next_before_id;
    appliedAuditFilters = filters;
  } catch {
    auditFailed.value = "审计查询失败，当前列表未更新。";
  } finally {
    auditLoading.value = false;
  }
}

async function loadResources(offset: number) {
  resources.value = await get("/resources", { offset });
  resourceOffset.value = offset;
}

async function loadGrantRequests(offset: number) {
  grantRequests.value = await get("/grant-requests", { offset });
  requestOffset.value = offset;
}

function requestGrant(resource: { id: number; name: string }) {
  open("grantRequest");
  form.value = { resource_id: resource.id, name: resource.name, action: "archive:download" };
}

async function decideRequest(id: number, decision: "approve" | "reject") {
  const result = await ElMessageBox.prompt(
    "填写处理原因",
    decision === "approve" ? "批准授权申请" : "拒绝授权申请",
    {
      inputValidator: (value) =>
        Boolean(value?.trim() && value.trim().length <= 250) || "请输入1至250个字符",
    }
  ).catch(() => null);
  if (!result) return;
  deciding.value = true;
  try {
    await request({
      url: `${base}/grant-requests/${id}/decision`,
      method: "post",
      data: { decision, reason: result.value.trim() },
    });
    await Promise.all([loadGrantRequests(requestOffset.value), loadPerson()]);
  } finally {
    deciding.value = false;
  }
}

function open(nextMode: Mode) {
  editingDepartment.value = undefined;
  mode.value = nextMode;
  form.value =
    nextMode === "grant"
      ? { scope: "department", effect: "allow", max_classification: 0 }
      : nextMode === "unit"
        ? { department_ids: [] }
        : {};
  dialog.value = true;
}

function editDepartment(dept: Overview["departments"][number]) {
  mode.value = "department";
  editingDepartment.value = dept.id;
  form.value = { name: dept.name, kind: dept.kind, parent_id: dept.parent_id ?? undefined };
  dialog.value = true;
}

async function save() {
  const data = { ...form.value };
  const body = {
    ...data,
    user_id: ["appointment", "grant"].includes(mode.value) ? personId.value : undefined,
    parent_id: data.parent_id || undefined,
    campus_id: data.campus_id || undefined,
    appointment_id: data.appointment_id || undefined,
    starts_at: data.starts_at?.toISOString(),
    ends_at: data.ends_at?.toISOString(),
  };
  saving.value = true;
  try {
    if (editingDepartment.value) {
      await request({
        url: `${base}/departments/${editingDepartment.value}`,
        method: "patch",
        data: { name: data.name, parent_id: data.parent_id || null },
      });
    } else if (mode.value === "grantRequest") {
      await request({
        url: `${base}/grant-requests`,
        method: "post",
        data: {
          resource_id: data.resource_id,
          action: data.action,
          reason: data.reason,
          ends_at: body.ends_at,
        },
      });
      dialog.value = false;
      tab.value = "grantRequests";
      await loadGrantRequests(0);
      return;
    } else {
      await request({ url: `${base}/${endpoints[mode.value]}`, method: "post", data: body });
    }
    dialog.value = false;
    if (["appointment", "grant"].includes(mode.value)) await loadPerson();
    else overview.value = await get("/overview");
  } finally {
    saving.value = false;
  }
}

async function revoke(kind: "appointments" | "grants", id: number) {
  const result = await ElMessageBox.prompt("填写撤销原因", "撤销确认", {
    inputValidator: (value) =>
      Boolean(value?.trim() && value.trim().length <= 250) || "请输入1至250个字符",
  }).catch(() => null);
  if (!result) return;
  await request({
    url: `${base}/${kind}/${id}/revoke`,
    method: "patch",
    data: { reason: result.value.trim() },
  });
  await loadPerson();
}

watch(tab, (active) => {
  if (active === "resources") void loadResources(0);
});
async function loadRolloutAccess() {
  try {
    rolloutVisible.value = (await api<{ visible: boolean }>("/rollouts/capabilities")).visible;
  } catch {
    rolloutVisible.value = false;
  }
}
onMounted(async () => {
  try {
    await Promise.all([
      get<{ manage: boolean; audit: boolean }>("/capabilities").then((value) => {
        capabilities.value = value;
      }),
      loadModules(),
      loadRolloutAccess(),
    ]);
    if (capabilities.value.manage) {
      await Promise.all([
        get<Overview>("/overview").then((data) => {
          overview.value = data;
        }),
        searchPeople(0),
      ]);
    }
    if (capabilities.value.audit) {
      await loadAudit([null]);
    }
    await loadGrantRequests(0);
  } finally {
    loading.value = false;
  }
});
</script>

<style scoped>
.portal-section {
  margin-block: 0.75rem 1.5rem;
}
.portal-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}
.portal-section h2 {
  font-size: 1.1rem;
  margin: 0 0 0.65rem;
}
.portal-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));
  gap: 0.6rem;
}
.portal-grid :deep(.el-button) {
  justify-content: flex-start;
  min-height: 2.6rem;
  height: auto;
  white-space: normal;
  margin: 0;
  text-align: left;
}
.return-link {
  margin-block: 0 0.5rem;
}

.actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-block: 12px;
}
.actions :deep(.el-input) {
  width: 220px;
}
h3 {
  margin: 18px 0 8px;
}
.hospital-audit-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: end;
  gap: 0.5rem;
  margin-bottom: 0.75rem;
}
.hospital-audit-filters :deep(.el-form-item) {
  margin-bottom: 0;
}
</style>
