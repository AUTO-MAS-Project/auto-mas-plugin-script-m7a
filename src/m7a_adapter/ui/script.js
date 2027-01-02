globalThis.__AUTO_MAS_PLUGIN_MODULE__ = (function () {
  const { vue, antd, ui, controls } = globalThis.__AUTO_MAS_HOST__
  const { computed, defineComponent, h, reactive, ref, watch } = vue

  const MAX_LIMIT = 9999

  return defineComponent({
    name: 'M7AScriptPanel',
    props: {
      panel: { type: Object, required: true },
    },
    setup(props) {
      const panel = props.panel

      // 词表缺失时返回 undefined，避免把原始键名渲染成说明文字。
      const text = key => {
        const value = panel.t(key)
        return value === key ? undefined : value
      }
      const label = (group, field) => ({
        text: text(`${group}.${field}.label`) ?? field,
        hint: text(`${group}.${field}.tip`),
        variant: 'form',
      })

      const disabled = computed(() => panel.locked.value || panel.busy.value)

      // 本地草稿：只保存时回写，丢失焦点或切换选项才提交。
      const draft = reactive({
        name: '',
        path: '',
        installed_version: '',
        auto_update_mode: 'BeforeRun',
        source: 'GitHub',
        channel: 'stable',
        mirror_chyan_cdk: '',
        last_result: '',
        failure_replay_enabled: false,
        close_game_after_run: true,
        run_time_limit: 60,
        run_times_limit: 2,
        hard_time_limit: 120,
      })

      function sync() {
        const values = panel.values.value ?? {}
        const info = values.info ?? {}
        const update = values.updates ?? {}
        const run = values.run ?? {}
        draft.name = info.name ?? ''
        draft.path = info.path ?? ''
        draft.installed_version = info.installed_version ?? ''
        draft.auto_update_mode = update.auto_update_mode ?? 'BeforeRun'
        draft.source = update.source ?? 'GitHub'
        draft.channel = update.channel ?? 'stable'
        draft.mirror_chyan_cdk = update.mirror_chyan_cdk ?? ''
        draft.last_result = update.last_result ?? ''
        draft.failure_replay_enabled = run.failure_replay_enabled ?? false
        draft.close_game_after_run = run.close_game_after_run ?? true
        draft.run_time_limit = run.run_time_limit ?? 60
        draft.run_times_limit = run.run_times_limit ?? 2
        draft.hard_time_limit = run.hard_time_limit ?? 120
      }

      watch(
        () => [panel.configRevision.value, panel.values.value],
        sync,
        { immediate: true, deep: true }
      )

      async function save(group, field, value) {
        const result = await panel.saveConfig([{ group, field, value }], 'commit')
        if (!result.ok) {
          panel.notify('error', result.message || text('panel.saveFailed') || 'Save failed')
        }
        return result.ok
      }

      // 同一时刻只允许一个动作：宿主对触发器本身也会去重，这里做按钮级 loading。
      const busyAction = ref('')
      async function run(group, field) {
        if (busyAction.value) return
        busyAction.value = `${group}.${field}`
        try {
          const outcome = await panel.runAction(group, field)
          if (outcome === 'error') {
            panel.notify('error', text('panel.actionFailed') || 'action failed')
          }
        } catch {
          panel.notify('error', text('panel.actionFailed') || 'action failed')
        } finally {
          busyAction.value = ''
        }
      }
      const actionLoading = (group, field) =>
        busyAction.value === `${group}.${field}`

      async function pickPath() {
        const result = await panel.pickPath({
          mode: 'folder',
          title: text('info.path.label'),
          defaultPath: draft.path || undefined,
        })
        if (result?.path) {
          draft.path = result.path
          await save('info', 'path', result.path)
        }
      }

      // 查找仅列出上游登记安装；弹层选择是本地草稿，保存须用户明确确认。
      const installChoices = ref([])
      const selectedInstall = ref(undefined)
      const installDialogOpen = ref(false)
      const savingInstall = ref(false)

      async function findInstall() {
        if (busyAction.value || disabled.value) return
        busyAction.value = 'action.discover'
        try {
          const result = await panel.request('GET', '/installation/discover')
          const payload = result?.data
          if (!result?.ok || payload?.code !== 200 || !Array.isArray(payload.data)) {
            panel.notify('error', text('panel.actionFailed') || 'Find install failed')
            return
          }
          if (!payload.data.length) {
            panel.notify('info', text('panel.noRegisteredInstall') || 'No registered install')
            return
          }
          installChoices.value = payload.data
          selectedInstall.value = payload.data.length === 1 ? payload.data[0].value : undefined
          installDialogOpen.value = true
        } catch {
          panel.notify('error', text('panel.actionFailed') || 'Find install failed')
        } finally {
          busyAction.value = ''
        }
      }

      function closeInstallChoices() {
        if (savingInstall.value) return
        installDialogOpen.value = false
        selectedInstall.value = undefined
        installChoices.value = []
      }

      async function saveInstallChoice() {
        const selected = selectedInstall.value
        if (!selected || savingInstall.value || disabled.value) return
        savingInstall.value = true
        try {
          if (await save('info', 'path', selected)) {
            draft.path = selected
            installDialogOpen.value = false
            selectedInstall.value = undefined
            installChoices.value = []
          }
        } catch {
          panel.notify('error', text('panel.saveFailed') || 'Save failed')
        } finally {
          savingInstall.value = false
        }
      }

      const fieldFrame = (meta, control) =>
        h(
          antd.FormItem,
          { class: 'm7a-field' },
          {
            label: () =>
              h(ui.FieldLabelWithHint, {
                text: meta.text,
                hint: meta.hint,
                variant: 'form',
              }),
            default: () => control,
          }
        )

      const numberField = (field, meta) =>
        fieldFrame(
          meta,
          h(antd.InputNumber, {
            value: draft[field],
            min: 1,
            max: MAX_LIMIT,
            precision: 0,
            size: 'large',
            class: 'm7a-number',
            disabled: disabled.value,
            'onUpdate:value': value => {
              if (typeof value === 'number') draft[field] = value
            },
            onBlur: () => void save('run', field, draft[field]),
          })
        )

      const runActionButton = (group, field, type) =>
        h(
          antd.Button,
          {
            type,
            size: 'large',
            loading: actionLoading(group, field),
            disabled: disabled.value,
            onClick: () => void run(group, field),
          },
          () => text(`${group}.${field}.label`) ?? field
        )

      const readOnly = (value, meta) =>
        fieldFrame(
          meta,
          h(antd.Input, {
            value,
            size: 'large',
            disabled: true,
            readonly: true,
          })
        )

      const selectField = (group, field, value, choices, meta, onChange) =>
        fieldFrame(
          meta,
          h(antd.Select, {
            value,
            size: 'large',
            class: 'm7a-select',
            disabled: disabled.value,
            listHeight: controls.DEFAULT_DROPDOWN_LIST_HEIGHT,
            getPopupContainer: controls.resolvePluginPopupContainer,
            options: choices.map(choice => ({
              value: choice,
              label: text(`${group}.${field}.options.${choice}`) ?? choice,
            })),
            onChange: next => {
              onChange(next)
              void save(group, field, next)
            },
          })
        )

      return () =>
        h('div', { class: 'm7a-page' }, [
          h(
            ui.SectionCard,
            { variant: 'plain', title: text('info.label') ?? 'info' },
            {
              default: () => [
                h('div', { class: 'm7a-grid m7a-grid--name-path' }, [
                  fieldFrame(
                    label('info', 'name'),
                    h(antd.Input, {
                      value: draft.name,
                      size: 'large',
                      disabled: disabled.value,
                      'onUpdate:value': value => {
                        draft.name = value ?? ''
                      },
                      onBlur: () => void save('info', 'name', draft.name),
                    })
                  ),
                  fieldFrame(
                    label('info', 'path'),
                    // 「查找安装」紧跟目录选择按钮，作为路径选择器的后续按钮。
                    h(
                      ui.PathPickerField,
                      {
                        modelValue: draft.path,
                        mode: 'folder',
                        size: 'large',
                        placeholder: text('info.path.label') ?? 'path',
                        pickLabel: text('panel.pickFolder') ?? 'Choose folder',
                        disabled: disabled.value,
                        'onUpdate:modelValue': value => {
                          draft.path = value ?? ''
                        },
                        onPick: () => void pickPath(),
                      },
                      {
                        'after-pick': () =>
                          h(
                            antd.Button,
                            {
                              size: 'large',
                              loading: actionLoading('action', 'discover'),
                              disabled: disabled.value,
                              onClick: () => void findInstall(),
                            },
                            () => text('action.discover.label') ?? 'discover'
                          ),
                      }
                    )
                  ),
                ]),
              ],
            }
          ),
          h(
            ui.SectionCard,
            { variant: 'plain', title: text('updates.label') ?? 'updates' },
            {
              default: () => [
                h('div', { class: 'm7a-grid m7a-grid--version' }, [
                  readOnly(draft.installed_version, label('info', 'installed_version')),
                  h('div', { class: 'm7a-inline m7a-inline--update' }, [
                    runActionButton('action', 'check_update', 'default'),
                    runActionButton('action', 'apply_update', 'primary'),
                  ]),
                ]),
                h('div', { class: 'm7a-grid m7a-grid--two' }, [
                  selectField(
                    'updates',
                    'auto_update_mode',
                    draft.auto_update_mode,
                    ['Off', 'BeforeRun'],
                    label('updates', 'auto_update_mode'),
                    value => {
                      draft.auto_update_mode = value
                    }
                  ),
                  selectField(
                    'updates',
                    'source',
                    draft.source,
                    ['GitHub', 'MirrorChyan'],
                    label('updates', 'source'),
                    value => {
                      draft.source = value
                    }
                  ),
                  selectField(
                    'updates',
                    'channel',
                    draft.channel,
                    ['stable', 'beta'],
                    label('updates', 'channel'),
                    value => {
                      draft.channel = value
                    }
                  ),
                  fieldFrame(
                    label('updates', 'mirror_chyan_cdk'),
                    h(antd.Input.Password, {
                      value: draft.mirror_chyan_cdk,
                      size: 'large',
                      autocomplete: 'off',
                      disabled: disabled.value,
                      'onUpdate:value': value => {
                        draft.mirror_chyan_cdk = value ?? ''
                      },
                      onBlur: () =>
                        void save('updates', 'mirror_chyan_cdk', draft.mirror_chyan_cdk),
                    })
                  ),
                  readOnly(draft.last_result, label('updates', 'last_result')),
                ]),
              ],
            }
          ),
          h(
            ui.SectionCard,
            { variant: 'plain', title: text('run.label') ?? 'run' },
            {
              default: () => [
                h('div', { class: 'm7a-grid m7a-grid--three' }, [
                  numberField('run_time_limit', label('run', 'run_time_limit')),
                  numberField('run_times_limit', label('run', 'run_times_limit')),
                  fieldFrame(label('run', 'failure_replay_enabled'), h(antd.Switch, {
                    checked: draft.failure_replay_enabled, disabled: disabled.value,
                    onChange: value => void save('run', 'failure_replay_enabled', value),
                  })),
                  numberField('hard_time_limit', label('run', 'hard_time_limit')),
                  fieldFrame(label('run', 'close_game_after_run'), h(antd.Switch, {
                    checked: draft.close_game_after_run, disabled: disabled.value,
                    onChange: value => void save('run', 'close_game_after_run', value),
                  })),
                ]),
              ],
            }
          ),
          h(antd.Modal, {
            open: installDialogOpen.value,
            title: text('action.discover.label') || 'Find install',
            okText: text('panel.savePath') || 'Save path',
            cancelText: text('panel.cancel') || 'Cancel',
            width: 680,
            confirmLoading: savingInstall.value,
            okButtonProps: { disabled: !selectedInstall.value || disabled.value },
            cancelButtonProps: { disabled: savingInstall.value },
            closable: !savingInstall.value,
            keyboard: !savingInstall.value,
            maskClosable: !savingInstall.value,
            onOk: () => void saveInstallChoice(),
            onCancel: closeInstallChoices,
          }, {
            default: () => h(antd.Select, {
              value: selectedInstall.value,
              options: installChoices.value,
              placeholder: text('panel.selectInstall') || 'Choose an install',
              style: { width: '100%' },
              disabled: savingInstall.value || disabled.value,
              'onUpdate:value': value => { selectedInstall.value = value },
            }),
          }),
        ])
    },
  })
})()
