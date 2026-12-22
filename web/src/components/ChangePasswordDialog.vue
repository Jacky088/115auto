<template>
  <el-dialog v-model="visible" title="修改用户名 / 密码" :width="'min(440px, calc(100vw - 36px))'" align-center class="pc-dialog">
    <el-form ref="pwdFormRef" :rules="pwdRules" :model="pwdForm" label-width="96px" autocomplete="off" @submit.prevent>
      <el-form-item label="用户名" prop="username">
        <el-input v-model="pwdForm.username" autocomplete="off" maxlength="32" placeholder="登录用户名" />
      </el-form-item>
      <el-form-item label="旧密码" prop="old">
        <el-input v-model="pwdForm.old" type="password" autocomplete="new-password" show-password placeholder="验证身份，必填" />
      </el-form-item>
      <el-form-item label="新密码" prop="new">
        <el-input
          v-model="pwdForm.new"
          type="password"
          autocomplete="new-password"
          show-password
          maxlength="128"
          placeholder="不修改密码请留空（8~128 位）"
        />
      </el-form-item>
      <el-form-item label="确认新密码" prop="confirm">
        <el-input
          v-model="pwdForm.confirm"
          type="password"
          autocomplete="new-password"
          show-password
          placeholder="再次输入新密码"
        />
      </el-form-item>
    </el-form>
    <div class="pwd-tips">
      <p class="pwd-tips-title">修改说明</p>
      <ul>
        <li>用户名：2~32 位，仅限中英文、数字与 @ . _ -；留空表示不修改用户名</li>
        <li>新密码：8~128 位，建议同时包含字母和数字；留空表示不修改密码</li>
        <li>两次新密码必须完全一致；修改任何一项都需先验证旧密码</li>
        <li>保存后将立即退出当前登录，请使用新的用户名 / 密码重新登录</li>
      </ul>
    </div>
    <template #footer>
      <el-button :disabled="saving" @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="saving" @click="changePwd">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { nextTick, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, errMsg, clearLoggedIn } from '../api'
import { resetAccountStore } from '../composables/accountStore'
import { resetWizardCache } from '../router'
import { alertWarning } from '../composables/confirmDialog'

const props = defineProps({
  username: { type: String, default: '' },
})

const router = useRouter()
const visible = ref(false)
const saving = ref(false)
const pwdForm = reactive({ username: '', old: '', new: '', confirm: '' })
const pwdFormRef = ref()

// 与后端 /api/auth/password 的校验规则保持一致
const _USERNAME_RE = /^[\w@.\-一-龥]{2,32}$/
const pwdRules = {
  username: [{
    validator: (_r, v, cb) => {
      if (!v) return cb()  // 留空 = 不修改用户名
      if (!_USERNAME_RE.test(v)) return cb(new Error('2~32 位，仅限中英文、数字与 @ . _ -'))
      cb()
    }, trigger: 'blur',
  }],
  old: [{ required: true, message: '请输入旧密码验证身份', trigger: 'blur' }],
  new: [{
    validator: (_r, v, cb) => {
      if (!v) return cb()  // 留空 = 不修改密码
      if (v.length < 8) return cb(new Error('新密码至少 8 位'))
      if (v.length > 128) return cb(new Error('新密码最长 128 位'))
      if (pwdForm.confirm && v !== pwdForm.confirm) return cb(new Error('两次输入的新密码不一致'))
      cb()
    }, trigger: 'blur',
  }],
  confirm: [{
    validator: (_r, v, cb) => {
      if (!pwdForm.new) return cb()  // 未填写新密码时忽略
      if (!v) return cb(new Error('请再次输入新密码'))
      if (v !== pwdForm.new) return cb(new Error('两次输入的新密码不一致'))
      cb()
    }, trigger: 'blur',
  }],
}

const open = () => {
  pwdForm.username = props.username
  pwdForm.old = ''
  pwdForm.new = ''
  pwdForm.confirm = ''
  visible.value = true
  nextTick(() => pwdFormRef.value?.clearValidate())
}

const changePwd = async () => {
  if (saving.value) return
  try {
    await pwdFormRef.value.validate()
  } catch { return }
  const uname = pwdForm.username.trim()
  if (!uname && !pwdForm.new) { alertWarning({ title: '请完善输入', message: '新用户名与新密码至少填写一项' }); return }
  if (uname === props.username && !pwdForm.new) { alertWarning({ title: '输入未变更', message: '请填写不同的新用户名或新密码' }); return }
  if (pwdForm.confirm && !pwdForm.new) { alertWarning({ title: '请完善输入', message: '已填写确认新密码，请同时填写新密码' }); return }
  saving.value = true
  try {
    await api.post('/api/auth/password', pwdForm)
    await api.post('/api/auth/logout').catch(() => {})
    clearLoggedIn()
    resetAccountStore()
    resetWizardCache()
    ElMessage.success('账号已更新，请使用新的用户名 / 密码重新登录')
    setTimeout(() => router.push('/login'), 800)
  } catch (e) { ElMessage.error(errMsg(e)) } finally { saving.value = false }
}

defineExpose({ open })
</script>

<style scoped>
.pwd-tips {
  margin-top: 4px; padding: 10px 12px; border-radius: 8px;
  background: var(--subcard-bg); border: 1px solid var(--saas-line);
}
.pwd-tips-title { margin: 0 0 6px; font-size: var(--fs-caption); font-weight: 600; color: var(--saas-text-main); }
.pwd-tips ul { margin: 0; padding-left: 16px; }
.pwd-tips li { font-size: var(--fs-caption); line-height: 1.8; color: var(--saas-text-sub); list-style: disc; }
</style>
