namespace ImageBoard.Modules.Comments.Domain;

internal enum CommentStatus : short { Active = 0, DeletedByAuthor = 1, DeletedByModerator = 2 }
