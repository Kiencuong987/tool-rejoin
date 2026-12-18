-- C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\heartbeat.lua
-- Autoexecute sieu nhe cho Delta Android:
-- 1) Heartbeat qua file (/sdcard/Delta/Workspace/rj_hb_<UserId>.json, <1ms, khong do game)
-- 2) Chong kick AFK 20 phut (Error 278) bang Anti-AFK (disable Idled + VirtualUser)
-- 3) Bao Teleport sang tran/server khac + tu nap lai qua queue_on_teleport neu Delta khong re-run autoexec

local PORT = 8765
local INTERVAL = 10
local USE_HTTP = false -- Delta dung writefile cuc nhanh, tranh loi treo luong cua request()
local ANTI_AFK = true  -- Chong Roblox kick sau 20 phut dung trong tran (Error 278)

task.spawn(function()
    if not game:IsLoaded() then
        pcall(function()
            game.Loaded:Wait()
        end)
    end
    task.wait(2)

    local Players = game:GetService("Players")
    local HttpService = game:GetService("HttpService")

    local player = Players.LocalPlayer
    while not player do
        task.wait(0.5)
        player = Players.LocalPlayer
    end

    -- Chi chan chay trung trong CUNG 1 server (JobId); khi tele sang tran/server moi tu khoi dong lai
    local currentJob = tostring(game.JobId or "") .. "_" .. tostring(game.PlaceId or "")
    if getgenv then
        if getgenv().__RJ_HB_JOB == currentJob and getgenv().__RJ_HB_RUNNING then
            return
        end
        getgenv().__RJ_HB_JOB = currentJob
        getgenv().__RJ_HB_RUNNING = true
    end

    -- Anti-AFK 2 lop: vo hieu hoa ket noi Idled cu + gia lap click phai ao moi khi Idled / dinh ky 10 phut
    local virtualUser = nil
    if ANTI_AFK then
        pcall(function()
            virtualUser = game:GetService("VirtualUser")
        end)

        pcall(function()
            if type(getconnections) == "function" then
                for _, conn in ipairs(getconnections(player.Idled)) do
                    pcall(function()
                        if conn.Disable then
                            conn:Disable()
                        elseif conn.Disconnect then
                            conn:Disconnect()
                        end
                    end)
                end
            end
        end)

        pcall(function()
            player.Idled:Connect(function()
                if virtualUser then
                    pcall(function()
                        virtualUser:CaptureController()
                        virtualUser:ClickButton2(Vector2.new())
                    end)
                end
            end)
        end)
    end

    local hasWriteFile = (type(writefile) == "function")
    local fileName = "rj_hb_" .. tostring(player.UserId) .. ".json"
    local httpDisabled = (not USE_HTTP) and hasWriteFile
    local cachedWaveLabel = nil
    local lastWaveScan = 0

    local function parseWaveText(txt)
        if type(txt) ~= "string" or #txt == 0 or #txt > 32 then
            return 0
        end
        local trimmed = string.match(txt, "^%s*(.-)%s*$")
        local numStr = string.match(trimmed, "^[Ww]ave%s*[:#%-]?%s*(%d+)$")
        if numStr then
            return tonumber(numStr) or 0
        end
        return 0
    end

    local function getCurrentWave()
        -- 1) Uu tien doc truc tiep tu workspace._DATA.WaveNum (Anime Adventures)
        local okData, dataWave = pcall(function()
            local dataFolder = workspace:FindFirstChild("_DATA")
            if dataFolder then
                local wn = dataFolder:FindFirstChild("WaveNum") or dataFolder:FindFirstChild("Wave")
                if wn and type(wn.Value) == "number" and wn.Value > 0 then
                    return math.floor(wn.Value)
                end
            end
            return 0
        end)
        if okData and type(dataWave) == "number" and dataWave > 0 then
            return dataWave
        end

        -- 2) Fallback: doc TextLabel "Wave 37" trong PlayerGui (co cache de khong ton CPU)
        local okUi, uiWave = pcall(function()
            if cachedWaveLabel and cachedWaveLabel.Parent then
                local w = parseWaveText(cachedWaveLabel.Text)
                if w > 0 then
                    return w
                end
            end
            local nowClock = os.clock()
            if (nowClock - lastWaveScan) < 20 then
                return 0
            end
            lastWaveScan = nowClock
            local pgui = player:FindFirstChild("PlayerGui")
            if not pgui then
                return 0
            end
            for _, inst in ipairs(pgui:GetDescendants()) do
                if inst:IsA("TextLabel") and inst.Visible then
                    local w = parseWaveText(inst.Text)
                    if w > 0 then
                        cachedWaveLabel = inst
                        return w
                    end
                end
            end
            return 0
        end)
        if okUi and type(uiWave) == "number" and uiWave > 0 then
            return uiWave
        end
        return 0
    end

    local function getRequestFn()
        return request
            or http_request
            or (syn and syn.request)
            or (http and http.request)
            or (fluxus and fluxus.request)
    end

    local function sendFile(status, errMsg, waveNum)
        if not hasWriteFile then
            return false
        end
        local ok = pcall(function()
            local payload = HttpService:JSONEncode({
                id = tostring(player.Name),
                uid = tostring(player.UserId),
                pid = tostring(game.PlaceId),
                gid = tostring(game.GameId),
                job = tostring(game.JobId),
                wave = tonumber(waveNum) or 0,
                status = tostring(status or "ok"),
                info = string.sub(tostring(errMsg or ""), 1, 160),
                ts = os.time(),
            })
            writefile(fileName, payload)
        end)
        return ok
    end

    local function sendHttpAsync(endpoint, status, errMsg, waveNum)
        if httpDisabled then
            return
        end
        task.spawn(function()
            local req = getRequestFn()
            if not req then
                httpDisabled = true
                return
            end
            local qs = "id=" .. HttpService:UrlEncode(tostring(player.Name))
                .. "&uid=" .. HttpService:UrlEncode(tostring(player.UserId))
                .. "&pid=" .. HttpService:UrlEncode(tostring(game.PlaceId))
                .. "&gid=" .. HttpService:UrlEncode(tostring(game.GameId))
                .. "&job=" .. HttpService:UrlEncode(tostring(game.JobId))
                .. "&wave=" .. tostring(tonumber(waveNum) or 0)
                .. "&status=" .. HttpService:UrlEncode(tostring(status or "ok"))
            if errMsg and errMsg ~= "" then
                qs = qs .. "&info=" .. HttpService:UrlEncode(string.sub(tostring(errMsg), 1, 160))
            end
            local url = string.format("http://127.0.0.1:%d/%s?%s", PORT, endpoint, qs)
            local ok = pcall(function()
                req({ Url = url, Method = "GET" })
            end)
            if not ok and hasWriteFile then
                httpDisabled = true
            end
        end)
    end

    local function isFatalDisconnectMsg(msg)
        local lower = string.lower(tostring(msg or ""))
        if lower == "" then
            return false
        end
        if string.find(lower, "teleport", 1, true) and not string.find(lower, "failed", 1, true) then
            return false
        end
        return string.find(lower, "277", 1, true)
            or string.find(lower, "267", 1, true)
            or string.find(lower, "278", 1, true)
            or string.find(lower, "279", 1, true)
            or string.find(lower, "268", 1, true)
            or string.find(lower, "272", 1, true)
            or string.find(lower, "273", 1, true)
            or string.find(lower, "274", 1, true)
            or string.find(lower, "529", 1, true)
            or string.find(lower, "lost connection", 1, true)
            or string.find(lower, "disconnected", 1, true)
            or string.find(lower, "kicked", 1, true)
            or string.find(lower, "idled", 1, true)
            or string.find(lower, "same account", 1, true)
            or string.find(lower, "shut down", 1, true)
            or string.find(lower, "server has closed", 1, true)
    end

    local teleporting = false
    local disconnected = false
    local disconnectReason = ""
    local queuedOnTeleport = false

    local function queueHeartbeatOnTeleport()
        if queuedOnTeleport then
            return
        end
        local qot = queue_on_teleport
            or queueonteleport
            or (syn and syn.queue_on_teleport)
            or (fluxus and fluxus.queue_on_teleport)
        if type(qot) ~= "function" then
            return
        end
        -- Tai lai chinh script rj_heartbeat.lua tu Delta/Autoexecute sau khi tele sang tran (neu Delta khong tu chay lai)
        local loaderCode = [[
pcall(function()
    if type(readfile) == "function" and type(loadstring) == "function" then
        for _, p in ipairs({"../Autoexecute/rj_heartbeat.lua", "rj_heartbeat.lua"}) do
            local ok, src = pcall(readfile, p)
            if ok and type(src) == "string" and #src > 100 then
                local fn = loadstring(src)
                if fn then fn() end
                return
            end
        end
    end
end)
]]
        local ok = pcall(qot, loaderCode)
        if ok then
            queuedOnTeleport = true
        end
    end

    local function reportTeleport(stateName)
        teleporting = true
        queueHeartbeatOnTeleport()
        sendFile("teleporting", tostring(stateName or "Started"))
        sendHttpAsync("teleport", "teleporting", tostring(stateName or "Started"))
    end

    local function reportDisconnect(reason)
        if disconnected or teleporting then
            return
        end
        disconnected = true
        disconnectReason = tostring(reason or "ErrorPrompt")
        sendFile("disconnected", disconnectReason)
        sendHttpAsync("disconnect", "disconnected", disconnectReason)
    end

    -- Bat su kien Teleport sang tran / server khac
    pcall(function()
        player.OnTeleport:Connect(function(state)
            if state == Enum.TeleportState.Started
                or state == Enum.TeleportState.InProgress
                or state == Enum.TeleportState.WaitingForServer
                or state == Enum.TeleportState.RequestedFromServer then
                reportTeleport(state.Name)
            elseif state == Enum.TeleportState.Failed then
                teleporting = false
            end
        end)
    end)

    -- Tach rieng listener CoreGui/GuiService sang luong doc lap
    task.spawn(function()
        task.wait(3)
        pcall(function()
            local GuiService = game:GetService("GuiService")
            GuiService.ErrorMessageChanged:Connect(function(msg)
                if isFatalDisconnectMsg(msg) and not teleporting then
                    task.delay(6, function()
                        if not teleporting and not disconnected then
                            reportDisconnect(msg)
                        end
                    end)
                end
            end)
        end)

        pcall(function()
            local CoreGui = game:GetService("CoreGui")
            local promptGui = CoreGui:FindFirstChild("RobloxPromptGui") or CoreGui:WaitForChild("RobloxPromptGui", 15)
            if not promptGui then
                return
            end
            local overlay = promptGui:FindFirstChild("promptOverlay") or promptGui:WaitForChild("promptOverlay", 15)
            if not overlay then
                return
            end
            local function checkChild(child)
                if child and child.Name == "ErrorPrompt" then
                    task.delay(6, function()
                        if teleporting or disconnected or not child.Parent then
                            return
                        end
                        local msgText = ""
                        pcall(function()
                            local errLabel = child:FindFirstChild("ErrorMessage", true)
                            if errLabel and errLabel.Text then
                                msgText = errLabel.Text
                            end
                        end)
                        if msgText == "" or isFatalDisconnectMsg(msgText) then
                            reportDisconnect(msgText ~= "" and msgText or "ErrorPrompt")
                        end
                    end)
                end
            end
            for _, c in ipairs(overlay:GetChildren()) do
                checkChild(c)
            end
            overlay.ChildAdded:Connect(checkChild)
        end)
    end)

    local first = true
    local lastAfkPulse = os.clock()
    local errCodeTicks = 0
    local guiServiceRef = nil
    pcall(function()
        guiServiceRef = game:GetService("GuiService")
    end)

    while true do
        if getgenv and getgenv().__RJ_HB_JOB ~= currentJob then
            break
        end

        -- Kiem tra truc tiep ma loi ket noi tu engine Roblox (khong can CoreGui, tranh sot Error 277/278/267)
        if not disconnected and not teleporting and guiServiceRef then
            local okCode, errCode = pcall(function()
                return guiServiceRef:GetErrorCode()
            end)
            if okCode and errCode and errCode ~= Enum.ConnectionError.OK then
                local errName = tostring(errCode.Name or errCode)
                if not string.find(string.lower(errName), "teleport", 1, true) then
                    errCodeTicks = errCodeTicks + 1
                    if errCodeTicks >= 2 then
                        reportDisconnect("ConnectionError:" .. errName)
                    end
                else
                    errCodeTicks = 0
                end
            else
                errCodeTicks = 0
            end
        end

        -- Giu cho Roblox khong bao gio cham moc 20 phut idle trong tran dai (moi 10 phut)
        if ANTI_AFK and virtualUser and (os.clock() - lastAfkPulse) >= 600 then
            lastAfkPulse = os.clock()
            pcall(function()
                virtualUser:CaptureController()
                virtualUser:ClickButton2(Vector2.new())
            end)
        end

        local st = "ok"
        local ep = "ping"
        local info = ""
        if disconnected then
            st = "disconnected"
            ep = "disconnect"
            info = disconnectReason
        elseif teleporting then
            st = "teleporting"
            ep = "teleport"
            info = "in_progress"
        end

        local curWave = getCurrentWave()
        local okFile = sendFile(st, info, curWave)
        sendHttpAsync(ep, st, info, curWave)

        if first then
            first = false
            pcall(function()
                print(string.format(
                    "[RJ-HB] Active | id=%s | uid=%s | place=%s | wave=%d | file=%s(%s) | antiafk=%s",
                    tostring(player.Name),
                    tostring(player.UserId),
                    tostring(game.PlaceId),
                    curWave,
                    tostring(okFile),
                    fileName,
                    tostring(ANTI_AFK)
                ))
            end)
        end

        task.wait(INTERVAL)
    end
end)
