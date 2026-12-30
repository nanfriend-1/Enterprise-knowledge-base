import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { Provider } from 'react-redux'
import { BrowserRouter } from 'react-router-dom'
import { App as AntApp, ConfigProvider } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import { store } from './app/store'
import { UnsavedProvider } from './app/unsaved'
import App from './App'
import './styles/global.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Provider store={store}>
      <ConfigProvider
        locale={zhCN}
        theme={{
          token: {
            colorPrimary: '#e8552f',
            colorInfo: '#e8552f',
            colorSuccess: '#3fa79d',
            colorWarning: '#e8a33d',
            colorError: '#d1432b',
            colorLink: '#e8552f',
            colorText: '#3a2a25',
            colorTextSecondary: '#8b7a70',
            colorBorder: '#efe0d5',
            colorBorderSecondary: '#f6ebe2',
            colorBgContainer: '#ffffff',
            colorBgLayout: '#fbf4ee',
            borderRadius: 8,
            borderRadiusLG: 12,
            fontSize: 14,
            fontFamily:
              "'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
          },
          components: {
            Layout: { siderBg: '#ffffff', bodyBg: '#fbf4ee', headerBg: '#ffffff' },
            Menu: {
              itemBg: 'transparent',
              itemColor: '#5c4a40',
              itemHoverBg: '#fbf1e9',
              itemHoverColor: '#3a2a25',
              itemSelectedBg: '#fce9e2',
              itemSelectedColor: '#c9472a',
              itemHeight: 40,
              itemBorderRadius: 8,
            },
            Card: { headerBg: '#ffffff' },
            Table: {
              headerBg: '#fbf1e9',
              headerColor: '#6b574d',
              borderColor: '#efe0d5',
              rowHoverBg: '#fff8f2',
            },
            Button: { fontWeight: 500, primaryShadow: 'none', defaultShadow: 'none' },
            Tabs: { inkBarColor: '#e8552f' },
          },
        }}
      >
        <AntApp>
          <BrowserRouter>
            <UnsavedProvider>
              <App />
            </UnsavedProvider>
          </BrowserRouter>
        </AntApp>
      </ConfigProvider>
    </Provider>
  </StrictMode>,
)
