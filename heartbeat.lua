-- C:\Users\MSI\.gemini\antigravity\scratch\roblox-android-rejoin\heartbeat.lua
-- Autoexecute script cho Delta / Executor Android
-- Ho tro: HTTP (127.0.0.1:8765) + File (writefile) + bao trang thai Teleport (khong bi rejoin nham khi vao tran)

local PORT = 8765
local INTERVAL = 10 -- gui tin hieu moi 10 giay

local Players = game:GetService("Players")
local HttpService = game:GetService("HttpService")
local CoreGui = game:GetService("CoreGui")
local GuiService = game:GetService("GuiService")

-- Chi chan chay trung trong CUNG 1 server (JobId); khi tele sang server/tran moi se tu khoi dong lai
local currentJob = tostring(game.JobId or "") .. "_" .. tostring(game.PlaceId or "")
if getgenv then
    if getgenv().__RJ_HB_JOB == currentJob and getgenv().__RJ_HB_RUNNING then
        return
    end
    getgenv().__RJ_HB_JOB = currentJob
    getgenv().__RJ_HB_RUNNING = true
end

local function getRequestFn()
    return request
        or http_request
        or (syn and syn.request)
        or (http and http.request)
        or (fluxus and fluxus.request)
end

local function httpGet(url)
    local req = getRequestFn()
    if req then
        local ok, res = pcall(function()
            return req({
                Url = url,
                Method = "GET",
            })
        end)
        if ok and res then
            local code = res.StatusCode or res.status_code or 200
            return code == 200, "req:" .. tostring(code)
        end
        return false, "req_err"
    else
        local ok = pcall(function()
            game:HttpGet(url)
        end)
        return ok, ok and "httpget:ok" or "httpget_err"
    end
end

local function buildQuery(name, userId, status, errMsg)
    local parts = {
        "id=" .. HttpService:UrlEncode(tostring(name)),
        "uid=" .. HttpService:UrlEncode(tostring(userId)),
        "pid=" .. HttpService:UrlEncode(tostring(game.PlaceId)),
        "gid=" .. HttpService:UrlEncode(tostring(game.GameId)),
        "job=" .. HttpService:UrlEncode(tostring(game.JobId)),
        "status=" .. HttpService:UrlEncode(tostring(status or "ok")),
    }
    if errMsg and errMsg ~= "" then
        table.insert(parts, "info=" .. HttpService:UrlEncode(string.sub(tostring(errMsg), 1, 160)))
    end
    return table.concat(parts, "&")
end

local function sendHttp(endpoint, name, userId, status, errMsg)
    local url = string.format(
        "http://127.0.0.1:%d/%s?%s",
        PORT,
        endpoint,
        buildQuery(name, userId, status, errMsg)
    )
    return httpGet(url)
end

local function sendFile(name, userId, status, errMsg)
    if type(writefile) ~= "function" then
        return false, "no_writefile"
    end
    local filename = "rj_hb_" .. tostring(userId) .. ".json"
    local payload = HttpService:JSONEncode({
        id = tostring(name),
        uid = tostring(userId),
        pid = tostring(game.PlaceId),
        gid = tostring(game.GameId),
        job = tostring(game.JobId),
        status = tostring(status or "ok"),
        info = tostring(errMsg or ""),
        ts = os.time(),
    })
    local ok = pcall(function()
        writefile(filename, payload)
    end)
    return ok, ok and filename or "write_err"
end

local function isFatalDisconnectMsg(msg)
    local lower = string.lower(tostring(msg or ""))
    if lower == "" then
        return false
    end
    -- Bo qua cac thong bao teleport tam thoi / cho chuyen server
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

task.spawn(function()
    local player = Players.LocalPlayer
    while not player do
        task.wait(0.5)
        player = Players.LocalPlayer
    end

    local teleporting = false
    local disconnected = false
    local disconnectReason = ""

    local function reportTeleport(stateName)
        teleporting = true
        sendFile(player.Name, player.UserId, "teleporting", tostring(stateName or "Started"))
        sendHttp("teleport", player.Name, player.UserId, "teleporting", tostring(stateName or "Started"))
    end

    local function reportDisconnect(reason)
        if disconnected or teleporting then
            return
        end
        disconnected = true
        disconnectReason = tostring(reason or "ErrorPrompt")
        sendFile(player.Name, player.UserId, "disconnected", disconnectReason)
        sendHttp("disconnect", player.Name, player.UserId, "disconnected", disconnectReason)
    end

    -- Bat su kien Teleport sang tran / server khac de bao tool TAM DUNG canh trong luc tele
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

    -- Phat hien hop thoai loi Roblox that su (cho 6 giay xac nhan tranh nham luc tele)
    pcall(function()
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
        local promptGui = CoreGui:FindFirstChild("RobloxPromptGui") or CoreGui:WaitForChild("RobloxPromptGui", 15)
        if promptGui then
            local overlay = promptGui:FindFirstChild("promptOverlay") or promptGui:WaitForChild("promptOverlay", 15)
            if overlay then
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
            end
        end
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

        local okFile, infoFile = sendFile(player.Name, player.UserId, st, info)
        local okHttp, infoHttp = sendHttp(ep, player.Name, player.UserId, st, info)

        if first then
            first = false
            pcall(function()
                print(string.format(
                    "[RJ-HB] Active | id=%s | uid=%s | place=%s | http=%s(%s) | file=%s(%s)",
                    tostring(player.Name),
                    tostring(player.UserId),
                    tostring(game.PlaceId),
                    tostring(okHttp),
                    tostring(infoHttp),
                    tostring(okFile),
                    tostring(infoFile)
                ))
            end)
        end

        task.wait(INTERVAL)
    end
end)
