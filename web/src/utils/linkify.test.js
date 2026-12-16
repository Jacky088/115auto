import { describe, it, expect } from 'vitest'
import { escapeHtml, highlightLinks } from './linkify'

const span = (s) => `<span class="hl-link">${s}</span>`

describe('escapeHtml', () => {
  it('转义 & < > 与单双引号', () => {
    expect(escapeHtml(`&<>"'`)).toBe('&amp;&lt;&gt;&quot;&#39;')
  })

  it('普通文本保持不变', () => {
    expect(escapeHtml('普通文本 abc 123')).toBe('普通文本 abc 123')
  })
})

describe('highlightLinks', () => {
  it('空值返回空字符串', () => {
    expect(highlightLinks('')).toBe('')
    expect(highlightLinks(null)).toBe('')
    expect(highlightLinks(undefined)).toBe('')
  })

  it('无链接文本原样返回（先转义 HTML）', () => {
    expect(highlightLinks('<script>alert(1)</script>')).toBe('&lt;script&gt;alert(1)&lt;/script&gt;')
  })

  it('高亮无协议的 115 分享链接与提取码', () => {
    const html = highlightLinks('链接 115.com/s/abc123?password=pw9 请查收')
    expect(html).toContain(span('115.com/s/abc123?password=pw9'))
  })

  it('高亮带协议与 www 的 115 分享链接', () => {
    const html = highlightLinks('https://www.115cdn.com/s/xyz')
    expect(html).toContain(span('https://www.115cdn.com/s/xyz'))
  })

  it('左边界保护：不把 xx115.com 从中间截成 115 分享链接', () => {
    const html = highlightLinks('xx115.com/s/abc')
    expect(html).not.toContain('hl-link')
  })

  it('高亮 115:// 链接', () => {
    const html = highlightLinks('115://abc123?password=pw9')
    expect(html).toContain(span('115://abc123?password=pw9'))
  })

  it('高亮 ed2k 链接', () => {
    const link = 'ed2k://|file|video.mkv|123456|0123456789abcdef0123456789abcdef|/'
    const html = highlightLinks(`下载 ${link}`)
    expect(html).toContain(span(link))
  })

  it('高亮 magnet 链接', () => {
    const link = 'magnet:?xt=urn:btih:ABCDEF0123456789ABCDEF0123456789ABCDEF01'
    const html = highlightLinks(link)
    expect(html).toContain(span(link))
  })

  it('高亮普通网页链接并保留尾随文字', () => {
    const html = highlightLinks('下载 https://example.com/file.zip 谢谢')
    expect(html).toBe(`下载 ${span('https://example.com/file.zip')} 谢谢`)
  })

  it('同一条消息中的多个链接分别高亮', () => {
    const a = '115.com/s/aaa'
    const b = 'https://example.com/b'
    const html = highlightLinks(`${a} 和 ${b}`)
    expect(html).toContain(span(a))
    expect(html).toContain(span(b))
  })

  it('链接中的 HTML 特殊字符先转义再包裹高亮', () => {
    const html = highlightLinks('115.com/s/abc')
    expect(html).toBe(span('115.com/s/abc'))
    expect(highlightLinks('115.com/s/abc" onmouseover="x')).not.toContain('onmouseover="x"')
  })
})
