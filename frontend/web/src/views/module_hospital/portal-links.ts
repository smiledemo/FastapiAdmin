import type { InjectionKey, Ref } from "vue";
import type { BusinessType } from "./assessment/types";

export type AssessmentTarget = {
  businessType: BusinessType;
  projectId: number;
  roundId?: number;
  nodeId?: number;
};

export type RunSource = {
  definition_id: number;
  run_id: number;
  snapshot_id: number;
};

export const portalLinks: InjectionKey<{
  active: Ref<string>;
  archive: (versionId: number) => void;
  assessment: (target: AssessmentTarget) => void;
  metric: (run: RunSource) => void;
}> = Symbol("hospital portal links");
