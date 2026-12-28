import { beforeEach, describe, expect, it } from 'vitest'
import {
  clearDirPickerMemory,
  dirPickerStorageKey,
  loadDirPickerMemory,
  saveDirPickerMemory,
} from './dirPickerMemory'

describe('dirPickerMemory', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('按场景键隔离保存与恢复，并限制最近使用数量', () => {
    saveDirPickerMemory('files-move', {
      remember: true,
      sortBy: 'mtime_desc',
      names: ['根目录', '电视剧', '国产剧'],
      ids: ['0', '4', '401'],
      recent: [
        { names: ['根目录', '电视剧', '国产剧'], ids: ['0', '4', '401'] },
        { names: ['根目录', '电影'], ids: ['0', '5'] },
        { names: ['根目录', '电影'], ids: ['0', '5'] },
        { names: ['根目录', '动漫', '国漫'], ids: ['0', '6', '601'] },
        { names: ['根目录', '云下载'], ids: ['0', '1'] },
        { names: ['根目录', '备份存档'], ids: ['0', '3'] },
      ],
    })
    const saved = loadDirPickerMemory('files-move')
    expect(saved.remember).toBe(true)
    expect(saved.sortBy).toBe('mtime_desc')
    expect(saved.names).toEqual(['根目录', '电视剧', '国产剧'])
    expect(saved.ids).toEqual(['0', '4', '401'])
    expect(saved.recent).toHaveLength(4)
    expect(saved.recent.map((r) => r.names.join('/'))).toEqual([
      '根目录/电视剧/国产剧',
      '根目录/电影',
      '根目录/动漫/国漫',
      '根目录/云下载',
    ])
    // 其他场景互不影响
    expect(loadDirPickerMemory('wash-archive').names).toEqual([])
  })

  it('非法路径与损坏数据安全回退默认值', () => {
    localStorage.setItem(dirPickerStorageKey('files-move'), '{bad json')
    expect(loadDirPickerMemory('files-move')).toEqual({
      remember: true,
      sortBy: 'default',
      names: [],
      ids: [],
      recent: [],
    })
    saveDirPickerMemory('files-move', { remember: false, sortBy: '', names: ['电影'], ids: ['5', '6'] })
    const saved = loadDirPickerMemory('files-move')
    expect(saved.remember).toBe(false)
    expect(saved.sortBy).toBe('default')
    expect(saved.names).toEqual([])
    expect(saved.ids).toEqual([])
  })

  it('清除记忆后回到初始状态', () => {
    saveDirPickerMemory('dedupe-dir', { names: ['根目录', '电影'], ids: ['0', '5'], sortBy: 'name_asc' })
    clearDirPickerMemory('dedupe-dir')
    const saved = loadDirPickerMemory('dedupe-dir')
    expect(saved.names).toEqual([])
    expect(saved.sortBy).toBe('default')
  })
})
