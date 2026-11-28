/**
 * 事故取证授权在页面上的关键交互测试：
 *
 * 1. 事故列表可以打开证据链，并明确展示「原取证申请是否足以结案」；
 * 2. 有业务参数的动作（开通取证授权 / 提交取证申请 / 修正记录）先弹表单；
 * 3. 结案按钮只在证据链判定可结案且有选中证据时可用。
 */
import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import WorkbenchView from '@/views/WorkbenchView.vue'

const accidentRows = [
  {
    id: 9,
    status: '已确认',
    pending: false,
    abnormal: false,
    事故编号: 'I9',
    发生时间: '2026-09-09',
    发生海域: '长江口圆圆沙警戒区',
    涉事船舶: '浙远渔6188',
    事故等级: '一般事故',
    人员伤亡: '无',
    污染情况: '无',
    上报时间: '2026-09-09',
    备注说明: '等待事故调查员取证',
  },
]

const chainFixture = {
  ok: true,
  accident_id: 9,
  accident_code: 'I9',
  accident_status: '已确认',
  closed: false,
  can_close: false,
  sufficient: false,
  original_request_sufficient: false,
  message: '原取证申请尚不足以继续结案：原取证申请 ER-0001：取证申请尚未返回，不足以继续结案',
  selected_evidence: [],
  logs: [
    {
      log_id: 40,
      log_code: 'V40',
      versions: [1],
      selected_version: null,
      selected_request_id: null,
      original_request_id: 1,
      original_request_sufficient: false,
      message: '取证申请尚未返回，不足以继续结案',
      requests: [
        {
          request_id: 1,
          request_code: 'ER-0001',
          grant_id: 1,
          grant_code: 'EA-0001',
          accident_code: 'I9',
          log_id: 40,
          log_code: 'V40',
          log_version: 1,
          fingerprint: 'abc',
          status: '取证中',
          original: true,
          requester: '调查员甲',
          requested_at: '2026-11-28T09:00:00+00:00',
          returned_at: '',
          content: '',
          permission_at_evidence: '授权中',
          permission_now: '授权中',
          grant_revoked_at: '',
          sufficient: false,
          reason: '取证申请尚未返回，不足以继续结案',
        },
      ],
    },
  ],
  grants: [
    {
      grant_id: 1,
      grant_code: 'EA-0001',
      status: '授权中',
      log_code: 'V40',
      log_version: 1,
      revoked_at: '',
      revoke_reason: '',
    },
  ],
  conflicts: [],
  invalid_requests: [],
  closure_snapshot: [],
  closed_at: '',
}

const fetchMock = vi.fn()

function jsonResponse(payload: unknown, ok = true) {
  return Promise.resolve({ ok, status: ok ? 200 : 400, json: async () => payload })
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal('fetch', fetchMock)
  fetchMock.mockImplementation((url: string) => {
    if (url.includes('/api/accident_log/9/evidence')) return jsonResponse(chainFixture)
    if (url.includes('/api/accident_log?')) {
      return jsonResponse({ items: accidentRows, total: 1, page: 1, size: 20 })
    }
    return jsonResponse({ ok: true, message: '已受理' })
  })
})

function mountView() {
  return mount(WorkbenchView, { props: { moduleKey: 'accident_log' } })
}

describe('事故取证授权页面', () => {
  it('打开证据链并明确原取证申请是否足以结案', async () => {
    const wrapper = mountView()
    await flushPromises()

    await wrapper.get('[data-testid="evidence-9"]').trigger('click')
    await flushPromises()

    const message = wrapper.get('[data-testid="evidence-message"]').text()
    expect(message).toContain('原取证申请尚不足以继续结案')
    expect(wrapper.text()).toContain('原取证申请是否足以结案：')
    expect(wrapper.text()).toContain('否')
    expect(wrapper.find('[data-testid="evidence-log-V40"]').exists()).toBe(true)
    // 没有可用证据时不能提交结案。
    expect(wrapper.get('[data-testid="submit-closure"]').attributes('disabled')).toBeDefined()
  })

  it('结案按钮在有已返回证据且可结案时可用', async () => {
    fetchMock.mockImplementation((url: string) => {
      if (url.includes('/api/accident_log/9/evidence')) {
        const ready = {
          ...chainFixture,
          can_close: true,
          sufficient: true,
          original_request_sufficient: true,
          message: '可提交结案：使用 1 份原日志证据（V40 v1）',
          selected_evidence: [
            {
              ...chainFixture.logs[0].requests[0],
              status: '已返回',
              sufficient: true,
              content: 'V40 v1 航行数据',
            },
          ],
        }
        return jsonResponse(ready)
      }
      if (url.includes('/api/accident_log?')) {
        return jsonResponse({ items: accidentRows, total: 1, page: 1, size: 20 })
      }
      return jsonResponse({ ok: true, message: '已受理' })
    })

    const wrapper = mountView()
    await flushPromises()
    await wrapper.get('[data-testid="evidence-9"]').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('可提交结案')
    expect(wrapper.text()).toContain('是')
    const button = wrapper.get('[data-testid="submit-closure"]')
    expect(button.attributes('disabled')).toBeUndefined()
  })

  it('开通取证授权先弹参数表单，再提交日志编号', async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url.includes('/actions')) return jsonResponse({ ok: true, message: '已开通' })
      if (url.includes('/api/accident_log/9/evidence')) return jsonResponse(chainFixture)
      if (url.includes('/api/accident_log?')) {
        return jsonResponse({ items: accidentRows, total: 1, page: 1, size: 20 })
      }
      return jsonResponse({ ok: true, message: '已受理' })
    })

    const wrapper = mountView()
    await flushPromises()

    await wrapper.get('[data-testid="action-9-开通取证授权"]').trigger('click')
    expect(wrapper.find('[data-testid="action-modal"]').exists()).toBe(true)
    const logInput = wrapper.get('[data-testid="action-日志编号"]')
    await logInput.setValue('V40')
    await wrapper.get('[data-testid="action-modal"] form').trigger('submit')
    await flushPromises()

    const actionCall = fetchMock.mock.calls.find(([url]) => String(url).includes('/actions'))
    expect(actionCall).toBeTruthy()
    const body = JSON.parse(String(actionCall?.[1]?.body))
    expect(body.action).toBe('开通取证授权')
    expect(body.values.日志编号).toBe('V40')
  })
})
