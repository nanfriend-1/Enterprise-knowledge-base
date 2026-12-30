import { createSlice, type PayloadAction } from '@reduxjs/toolkit'
import type { Role } from '../../types'

interface AuthState {
  role: Role
}

const ROLES: Role[] = ['employee', 'admin', 'super_admin']
const stored = localStorage.getItem('hr-role') as Role | null

const initialState: AuthState = {
  role: stored && ROLES.includes(stored) ? stored : 'employee',
}

const authSlice = createSlice({
  name: 'auth',
  initialState,
  reducers: {
    setRole(state, action: PayloadAction<Role>) {
      state.role = action.payload
      localStorage.setItem('hr-role', action.payload)
    },
  },
})

export const { setRole } = authSlice.actions
export default authSlice.reducer
