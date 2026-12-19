{{- define "qedra.name" -}}{{ .Release.Name }}{{- end -}}
{{- define "qedra.image" -}}{{ $.root.Values.image.registry }}/{{ .name }}:{{ $.root.Values.image.tag | default $.root.Chart.AppVersion }}{{- end -}}
{{- define "qedra.labels" -}}
app.kubernetes.io/name: qedra
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Values.image.tag | default .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}
{{- define "qedra.selector" -}}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}
{{- define "qedra.container" -}}
securityContext:
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: true
  capabilities: {drop: [ALL]}
{{- end -}}
{{- define "qedra.pod" -}}
{{- with .Values.imagePullSecrets }}
imagePullSecrets: {{ toYaml . | nindent 2 }}
{{- end }}
securityContext: {{ toYaml .Values.podSecurityContext | nindent 2 }}
automountServiceAccountToken: false
{{- end -}}
{{- define "qedra.trusted" -}}
{{- range .Values.trustedProxies }}
- --trusted-proxy
- {{ . | quote }}
{{- end }}
{{- end -}}
