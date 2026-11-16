{{/* Pod and container security shared by the migrate Job and the scan CronJob. */}}
{{- define "privacy-scan.podSecurity" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
{{- if .fsGroup }}
fsGroup: 10001
{{- end }}
seccompProfile:
  type: RuntimeDefault
{{- end }}

{{- define "privacy-scan.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end }}

{{- define "privacy-scan.storeUrl" -}}
- name: PII_STORE_URL
  valueFrom:
    secretKeyRef:
      name: {{ .Values.secret.name }}
      key: store-url
{{- end }}
