import { describe, expect, it } from 'vitest'
import { composeRenamedName, hasExtensionChanged, splitFileName } from './fileNameUtils'

describe('fileNameUtils', () => {
  it('splits standard video and subtitle filenames cleanly', () => {
    expect(splitFileName('广州风云.S01E10.2160p.WEB-DL.H265.mkv', false)).toEqual({
      hasExt: true,
      base: '广州风云.S01E10.2160p.WEB-DL.H265',
      ext: '.mkv',
    })
    expect(splitFileName(' movie.zh-CN.srt ', false)).toEqual({
      hasExt: true,
      base: ' movie.zh-CN',
      ext: '.srt',
    })
  })

  it('does not split directories, dotfiles, extensionless or non-ascii suffix names', () => {
    expect(splitFileName('凡人修仙传 (2020)', true)).toEqual({
      hasExt: false,
      base: '凡人修仙传 (2020)',
      ext: '',
    })
    expect(splitFileName('Season.01', true)).toEqual({
      hasExt: false,
      base: 'Season.01',
      ext: '',
    })
    expect(splitFileName('.gitignore', false).hasExt).toBe(false)
    expect(splitFileName('README', false).hasExt).toBe(false)
    expect(splitFileName('电影名.完整版', false).hasExt).toBe(false)
  })

  it('composes renamed filename and deduplicates pasted extension when locked', () => {
    expect(
      composeRenamedName({
        base: '阿凡达 (2009)',
        fullName: 'old.mkv',
        origExt: '.mkv',
        lockExt: true,
      }),
    ).toEqual({ name: '阿凡达 (2009).mkv', deduped: false })

    expect(
      composeRenamedName({
        base: '阿凡达 (2009).mkv',
        fullName: 'old.mkv',
        origExt: '.mkv',
        lockExt: true,
      }),
    ).toEqual({ name: '阿凡达 (2009).mkv', deduped: true })

    expect(
      composeRenamedName({
        base: '阿凡达 (2009).MKV',
        fullName: 'old.mkv',
        origExt: '.mkv',
        lockExt: true,
      }),
    ).toEqual({ name: '阿凡达 (2009).mkv', deduped: true })

    expect(
      composeRenamedName({
        base: 'ignored',
        fullName: '  阿凡达 (2009).mp4  ',
        origExt: '.mkv',
        lockExt: false,
      }),
    ).toEqual({ name: '阿凡达 (2009).mp4', deduped: false })
  })

  it('detects real extension changes accurately', () => {
    expect(hasExtensionChanged('a.mkv', 'b.mkv', false)).toBe(false)
    expect(hasExtensionChanged('a.mkv', 'b.MKV', false)).toBe(false)
    expect(hasExtensionChanged('a.mkv', 'b.mp4', false)).toBe(true)
    expect(hasExtensionChanged('a.mkv', 'b', false)).toBe(true)
    expect(hasExtensionChanged('dir.old', 'dir.new', true)).toBe(false)
    expect(hasExtensionChanged('README', 'README.txt', false)).toBe(false)
  })
})
