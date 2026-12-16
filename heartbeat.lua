-- C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\heartbeat.lua
-- Autoexecute sieu nhe cho Delta Android (khong goi HTTP blocking de tranh do game khi execute)
-- Ghi tin hieu truc tiep ra /sdcard/Delta/Workspace/rj_hb_<UserId>.json (<1ms, khong treo luong)

local PORT = 8765
local INTERVAL = 10
local USE_HTTP = false -- Delta dung writefile ra /sdcard/Delta/Workspace cuc nhanh, khong can HTTP (tranh do/treo)

task.spawn(function()
    -- Cho game load xong hoan toan de khong xung dot voi Delta Autoexecute va script farm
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

    -- Chi chan chay trung trong CUNG 1 server (JobId); khi tele sang tran moi tu khoi dong lai
    local currentJob = tostring(game.JobId or "") .. "_" .. tostring(game.PlaceId or "")
    if getgenv then
        if getgenv().__RJ_HB_JOB == currentJob and getgenv().__RJ_HB_RUNNING then
            return
        end
        getgenv().__RJ_HB_JOB = currentJob
        getgenv().__RJ_HB_RUNNING = true
    end

    local hasWriteFile = (type(writefile) == "function")
    local fileName = "rj_hb_" .. tostring(player.UserId) .. ".json"
    local httpDisabled = (not USE_HTTP) and hasWriteFile

    local function getRequestFn()
        return request
            or http_request
            or (syn and syn.request)
            or (http and http.request)
            or (fluxus and fluxus.request)
    end

    local function sendFile(status, errMsg)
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
                status = tostring(status or "ok"),
                info = string.sub(tostring(errMsg or ""), 1, 160),
                ts = os.time(),
            })
            writefile(fileName, payload)
        end)
        return ok
    end

    local function sendHttpAsync(endpoint, status, errMsg)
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

    local function reportTeleport(stateName)
        teleporting = true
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

    -- Bat su kien Teleport sang tran / server khac (chi ghi file cuc nhanh, khong block)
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

    -- Tach rieng listener CoreGui/GuiService sang luong doc lap de khong bao gio block vong lap chinh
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
    while true do
        if getgenv and getgenv().__RJ_HB_JOB ~= currentJob then
            break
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

        local okFile = sendFile(st, info)
        sendHttpAsync(ep, st, info)

        if first then
            first = false
            pcall(function()
                print(string.format(
                    "[RJ-HB] Active | id=%s | uid=%s | place=%s | file=%s(%s)",
                    tostring(player.Name),
                    tostring(player.UserId),
                    tostring(game.PlaceId),
                    tostring(okFile),
                    fileName
                ))
            end)
        end

        task.wait(INTERVAL)
    end
end)
