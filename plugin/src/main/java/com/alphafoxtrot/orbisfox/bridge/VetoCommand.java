package com.alphafoxtrot.orbisfox.bridge;

import com.hypixel.hytale.server.core.Message;
import com.hypixel.hytale.server.core.command.system.AbstractCommand;
import com.hypixel.hytale.server.core.command.system.CommandContext;
import com.hypixel.hytale.server.core.command.system.CommandSender;

import java.util.concurrent.CompletableFuture;

/**
 * /veto: lets an operator cancel the automatic restart or update OrbisFox is counting down to.
 * Only players with the "orbisfox.veto" permission may use it (operators have every permission).
 */
final class VetoCommand extends AbstractCommand {

    static final String PERMISSION = "orbisfox.veto";
    private final Tracker tracker;

    VetoCommand(String name, Tracker tracker) {
        super(name, "Cancel OrbisFox's automatic restart or update");
        this.tracker = tracker;
        requirePermission(PERMISSION);
    }

    @Override
    protected CompletableFuture<Void> execute(CommandContext ctx) {
        CommandSender sender = ctx.sender();
        tracker.onVeto(sender.getUuid(), sender.getUsername());
        // Only OrbisFox knows whether anything is counting down, so don't claim success here: its
        // answer follows in a moment ("<name> cancelled the restart." or "nothing to cancel").
        ctx.sendMessage(Message.raw("[OrbisFox] Checking for a countdown to cancel...").color("#9AA4AE"));
        return CompletableFuture.completedFuture(null);
    }
}
