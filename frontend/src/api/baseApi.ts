import { createApi, fetchBaseQuery } from '@reduxjs/toolkit/query/react'
import type { RootState } from '../app/store'

export const api = createApi({
  reducerPath: 'api',
  baseQuery: fetchBaseQuery({
    baseUrl: '/api',
    prepareHeaders: (headers, { getState }) => {
      const role = (getState() as RootState).auth.role
      headers.set('X-Role', role)
      return headers
    },
  }),
  tagTypes: ['Conversations', 'Messages', 'Docs', 'Collections', 'Evals', 'Feedback', 'Settings', 'Health'],
  endpoints: () => ({}),
})
